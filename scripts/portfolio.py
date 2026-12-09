"""Screenshot each site in portfolio/sites.json, run Lighthouse on it, and
rewrite the README section between the PORTFOLIO markers."""
import json, os, pathlib, re, sys, time, urllib.error, urllib.parse, urllib.request
from PIL import Image

ROOT = pathlib.Path(__file__).resolve().parent.parent
SITES = json.loads((ROOT / "portfolio/sites.json").read_text())
CATEGORIES = [("performance", "Performance"), ("accessibility", "Accessibility"),
              ("best-practices", "Best Practices"), ("seo", "SEO")]

def screenshot(site):
    """Real-time wait (not virtual time) so intro animations finish first."""
    from playwright.sync_api import sync_playwright
    png = ROOT / f"portfolio/{site['slug']}.png"
    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": 1440, "height": 900})
        try:
            page.goto(site["url"], wait_until="networkidle", timeout=60000)
        except Exception:
            page.goto(site["url"], wait_until="load", timeout=60000)
        page.wait_for_timeout(8000)
        page.screenshot(path=str(png))
        browser.close()
    img = Image.open(png).convert("RGB")
    img.thumbnail((960, 600))
    img.save(ROOT / f"portfolio/{site['slug']}.jpg", quality=82, optimize=True, progressive=True)
    png.unlink()

PSI = "https://www.googleapis.com/pagespeedonline/v5/runPagespeed"
SKIP_MODES = {"notApplicable", "manual", "informative"}
SCORES = ROOT / "portfolio/scores.json"

class PSIUnavailable(Exception):
    """PageSpeed Insights refused or failed; the run keeps the last scores instead."""

def psi(url):
    """One mobile PageSpeed Insights run, retried on rate limits and server errors."""
    params = [("url", url), ("strategy", "mobile")] + [("category", c.upper().replace("-", "_")) for c, _ in CATEGORIES]
    if os.environ.get("PSI_API_KEY"):
        params.append(("key", os.environ["PSI_API_KEY"]))
    for attempt in range(5):
        try:
            with urllib.request.urlopen(PSI + "?" + urllib.parse.urlencode(params), timeout=120) as r:
                return json.load(r)["lighthouseResult"]
        except urllib.error.HTTPError as e:
            if e.code != 429 and e.code < 500 or attempt == 4:
                raise PSIUnavailable(f"PSI {e.code} for {url}: {e.read().decode()[:300]}")
        except (urllib.error.URLError, TimeoutError) as e:
            if attempt == 4:
                raise PSIUnavailable(f"PSI unreachable for {url}: {e}")
        time.sleep(15 * (attempt + 1))

def seo_score(lhr, preview):
    """Lighthouse's weighted SEO mean. Preview deployments are noindexed on purpose,
    so they skip the is-crawlable audit; production sites are scored as-is."""
    num = den = 0
    for ref in lhr["categories"]["seo"]["auditRefs"]:
        audit = lhr["audits"][ref["id"]]
        if not ref["weight"] or audit["scoreDisplayMode"] in SKIP_MODES:
            continue
        if preview and ref["id"] == "is-crawlable":
            continue
        num += ref["weight"] * (audit["score"] or 0)
        den += ref["weight"]
    return round(num / den * 100)

def lighthouse(site):
    """Median of three mobile PageSpeed Insights runs per category, since single runs are noisy."""
    runs = []
    for _ in range(3):
        lhr = psi(site["url"])
        scores = {c: round(lhr["categories"][c]["score"] * 100) for c, _ in CATEGORIES}
        scores["seo"] = seo_score(lhr, site.get("preview", False))
        runs.append(scores)
    return {c: sorted(r[c] for r in runs)[1] for c, _ in CATEGORIES}

# Label widths (tenths of a px, Verdana 11px) as shields.io measures them; digits are ~7px each.
LABEL_WIDTH = {"Performance": 690, "Accessibility": 670, "Best Practices": 770, "SEO": 230}

def badge(label, score):
    """Write a flat-square badge SVG into the repo, so the README never depends on
    shields.io answering GitHub's image proxy (which renders a broken image when it times out)."""
    color = "0cce6b" if score >= 90 else "ffa400" if score >= 50 else "ff4e42"
    lt, vt = LABEL_WIDTH[label], 70 * len(str(score))
    lw, vw = lt // 10 + 10, vt // 10 + 10
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{lw + vw}" height="20" role="img" aria-label="{label}: {score}">'
           f'<title>{label}: {score}</title><g shape-rendering="crispEdges"><rect width="{lw}" height="20" fill="#555"/>'
           f'<rect x="{lw}" width="{vw}" height="20" fill="#{color}"/></g><g fill="#fff" text-anchor="middle" '
           f'font-family="Verdana,Geneva,DejaVu Sans,sans-serif" text-rendering="geometricPrecision" font-size="110">'
           f'<text x="{lw * 5 + 10}" y="140" textLength="{lt}" transform="scale(.1)">{label}</text>'
           f'<text x="{lw * 10 + vw * 5 - 10}" y="140" textLength="{vt}" transform="scale(.1)">{score}</text></g></svg>\n')
    name = f"portfolio/badges/{label.lower().replace(' ', '-')}-{score}.svg"
    (ROOT / name).parent.mkdir(exist_ok=True)
    (ROOT / name).write_text(svg)
    return f'<img src="{name}" alt="{label} {score}" />'

def cell(site, scores):
    badges = ("\n      ".join(badge(label, scores[c]) for c, label in CATEGORIES) if scores
              else "<sub><i>Lighthouse scores pending</i></sub>")
    return f"""    <td width="50%" valign="top">
      <a href="{site['url']}"><img src="portfolio/{site['slug']}.jpg" alt="{site['name']} homepage" /></a>
      <br /><b><a href="{site['url']}">{site['name']}</a></b>{" †" if site.get("preview") else ""}
      <br /><sub>{site['blurb']}</sub>
      <br />
      {badges}
    </td>"""

def main():
    cells = []
    saved = json.loads(SCORES.read_text()) if SCORES.exists() else {}
    psi_down = False  # once the daily quota is gone, stop asking for the rest of the run
    for site in SITES:
        print("::group::" + site["name"]); sys.stdout.flush()
        screenshot(site)
        if not psi_down:
            try:
                saved[site["slug"]] = lighthouse(site)
            except PSIUnavailable as e:
                psi_down = True
                print(f"::warning::{e} Keeping the last saved scores.")
        scores = saved.get(site["slug"])
        print(scores); print("::endgroup::")
        cells.append(cell(site, scores))
    SCORES.write_text(json.dumps({s["slug"]: saved[s["slug"]] for s in SITES if s["slug"] in saved}, indent=2) + "\n")
    rows = ["  <tr>\n" + "\n".join(cells[i:i + 2]) + "\n  </tr>" for i in range(0, len(cells), 2)]
    section = ("<!-- PORTFOLIO:START -->\n<table>\n" + "\n".join(rows) +
               "\n</table>\n\n<sub>Lighthouse scores are mobile via PageSpeed Insights, median of three runs, refreshed weekly. "
               "† Preview deployment, noindexed until launch, so SEO excludes the indexability check.</sub>\n<!-- PORTFOLIO:END -->")
    readme = ROOT / "README.md"
    text = re.sub(r"<!-- PORTFOLIO:START -->.*<!-- PORTFOLIO:END -->", lambda _: section,
                  readme.read_text(), flags=re.S)
    readme.write_text(text)

main()
