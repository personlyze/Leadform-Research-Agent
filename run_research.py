import csv
import re
from pathlib import Path

from googleapiclient.http import MediaFileUpload
from playwright.sync_api import sync_playwright, TimeoutError as PlaywrightTimeout

from run_one_site import google_services, safe_name

PROJECT_DIR = Path(__file__).resolve().parent
COMPANIES_FILE = PROJECT_DIR / "companies.csv"
SCREENSHOT_DIR = PROJECT_DIR / "screenshots"
LINK_WORDS = (
    "contact", "enquire", "inquire", "enquiry", "get in touch", "book", "visit",
    "register", "interest", "request", "project", "property", "residence",
)

def read_companies():
    with COMPANIES_FILE.open(newline="", encoding="utf-8") as file:
        return list(csv.DictReader(file))

def close_popups(page):
    """Dismiss common cookie banners and open hidden lead modals if present."""
    for text in ("Accept", "Accept all", "I agree", "Allow all", "Got it"):
        try:
            button = page.get_by_text(text, exact=True).first
            if button.is_visible(timeout=500):
                button.click(timeout=1000)
                break
        except Exception:
            pass

def trigger_modal_forms(page):
    """Click common 'Enquire Now' or 'Contact Us' buttons to trigger popup lead forms."""
    for keyword in ("Enquire Now", "Contact Us", "Get in Touch", "Book Now", "Inquire"):
        try:
            btn = page.get_by_text(re.compile(keyword, re.IGNORECASE)).first
            if btn.is_visible(timeout=800):
                btn.click(timeout=1500)
                page.wait_for_timeout(1000)
                break
        except Exception:
            pass

def candidate_urls(page, home_url, direct_form_url=""):
    scored = []
    if direct_form_url and direct_form_url.startswith("http"):
        scored.append((200, direct_form_url))
    
    scored.append((100, home_url))
    
    try:
        links = page.locator("a[href]").evaluate_all(
            """links => links.map(a => ({
                href: a.href,
                text: (a.innerText || a.getAttribute('aria-label') || '').trim()
            }))"""
        )
        host = re.sub(r"^www\.", "", page.url.split("/")[2])
        for link in links:
            href = link["href"]
            text = link["text"].lower()
            if not href.startswith("http") or re.sub(r"^www\.", "", href.split("/")[2]) != host:
                continue
            haystack = f"{text} {href.lower()}"
            score = sum(word in haystack for word in LINK_WORDS)
            if score:
                scored.append((score, href))
    except Exception:
        pass

    unique = []
    seen = set()
    for _, url in sorted(scored, key=lambda item: item[0], reverse=True):
        if url not in seen:
            unique.append(url)
            seen.add(url)
    return unique[:12]

def form_fields(target):
    fields = target.locator("input, select, textarea").evaluate_all(
        """elements => elements
        .filter(el => !['hidden', 'submit', 'button', 'reset', 'image'].includes(el.type))
        .map(el => {
            const text = node => (node?.innerText || node?.textContent || '').replace(/\s+/g, ' ').trim();
            const labelledBy = (el.getAttribute('aria-labelledby') || '').split(/\s+/)
                .map(id => text(document.getElementById(id))).find(Boolean);
            const external = el.id && document.querySelector(`label[for="${el.id}"]`);
            const wrapping = el.closest('label');
            const dropdown = el.closest('.dropDownDiv');
            const dropdownLabel = text(dropdown?.parentElement?.querySelector(':scope > label'));
            const placeholder = el.getAttribute('placeholder');
            return {
              label: (text(external) || text(wrapping) || el.getAttribute('aria-label') || labelledBy ||
                      dropdownLabel || el.getAttribute('data-placeholder') ||
                      (!/^search\s*\.*$/i.test(placeholder || '') && placeholder) || el.name || 'Unlabelled field').trim()
            };
        })"""
    )
    seen = set()
    return [field for field in fields if not (field["label"] in seen or seen.add(field["label"]))]

def find_form(page, home_url, direct_form_url=""):
    best = None
    for url in candidate_urls(page, home_url, direct_form_url):
        try:
            page.goto(url, wait_until="domcontentloaded", timeout=45000)
            page.wait_for_timeout(1500)
            close_popups(page)
            trigger_modal_forms(page)

            # Check standard <form> elements
            forms = page.locator("form")
            for index in range(forms.count()):
                form = forms.nth(index)
                if not form.is_visible():
                    continue
                fields = form_fields(form)
                if fields and (best is None or len(fields) > len(best["fields"])):
                    best = {"url": page.url, "form": form, "fields": fields}

            # Fallback for non-standard <div> container forms
            if not best:
                div_containers = page.locator("div, section, main")
                for index in range(min(div_containers.count(), 15)):
                    container = div_containers.nth(index)
                    if container.is_visible():
                        fields = form_fields(container)
                        if len(fields) >= 2 and (best is None or len(fields) > len(best["fields"])):
                            best = {"url": page.url, "form": container, "fields": fields}

        except PlaywrightTimeout:
            continue
        except Exception:
            continue
    return best

def inspect_company(page, company, website, direct_form_url=""):
    SCREENSHOT_DIR.mkdir(exist_ok=True)
    start_url = direct_form_url if direct_form_url and direct_form_url.startswith("http") else website
    try:
        page.goto(start_url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2000)
        close_popups(page)
        
        result = find_form(page, website, direct_form_url)
        if not result:
            return {"company": company, "website": website, "form_url": "Not found", "fields": ["No usable lead form found"], "screenshot": None}
        
        screenshot = SCREENSHOT_DIR / f"{safe_name(company)}.png"
        result["form"].screenshot(path=str(screenshot))
        return {"company": company, "website": website, "form_url": result["url"], "fields": [item["label"] for item in result["fields"]], "screenshot": screenshot}
    except Exception as error:
        return {"company": company, "website": website, "form_url": "Could not scan", "fields": [f"Scan issue: {type(error).__name__}"], "screenshot": None}

def upload_image(drive, screenshot):
    uploaded = drive.files().create(
        body={"name": screenshot.name, "mimeType": "image/png"},
        media_body=MediaFileUpload(str(screenshot), mimetype="image/png"), fields="id"
    ).execute()
    drive.permissions().create(fileId=uploaded["id"], body={"type": "anyone", "role": "reader"}).execute()
    return f"https://drive.google.com/uc?export=download&id={uploaded['id']}"

def add_slide(slides, presentation_id, number, item, image_url):
    slide_id = f"slide{number}"
    title_id = f"title{number}"
    requests = [
        {"createSlide": {"objectId": slide_id, "slideLayoutReference": {"predefinedLayout": "BLANK"}}},
        {"createShape": {"objectId": title_id, "shapeType": "TEXT_BOX", "elementProperties": {
            "pageObjectId": slide_id, "size": {"width": {"magnitude": 9000000, "unit": "EMU"}, "height": {"magnitude": 500000, "unit": "EMU"}},
            "transform": {"scaleX": 1, "scaleY": 1, "translateX": 250000, "translateY": 150000, "unit": "EMU"}}}},
        {"insertText": {"objectId": title_id, "insertionIndex": 0, "text": f"{item['company']} — lead form"}},
    ]
    if image_url:
        requests.append({"createImage": {"objectId": f"image{number}", "url": image_url, "elementProperties": {
            "pageObjectId": slide_id, "size": {"width": {"magnitude": 8500000, "unit": "EMU"}, "height": {"magnitude": 5000000, "unit": "EMU"}},
            "transform": {"scaleX": 1, "scaleY": 1, "translateX": 400000, "translateY": 800000, "unit": "EMU"}}}})
    slides.presentations().batchUpdate(presentationId=presentation_id, body={"requests": requests}).execute()

def create_outputs(results):
    sheets, slides, drive = google_services()
    sheet = sheets.spreadsheets().create(body={"properties": {"title": "Lead-form research"}}).execute()
    
    max_fields = max((len(item["fields"]) for item in results), default=0)
    field_headers = [f"Field {i + 1}" for i in range(max_fields)]
    
    rows = [["Company name", "Website", "Form URL"] + field_headers]
    for item in results:
        rows.append([item["company"], item["website"], item["form_url"]] + item["fields"])

    sheets.spreadsheets().values().update(
        spreadsheetId=sheet["spreadsheetId"], 
        range="Sheet1!A1", 
        valueInputOption="RAW", 
        body={"values": rows}
    ).execute()

    presentation = slides.presentations().create(body={"title": "Lead-form research"}}).execute()
    first_slide = presentation["slides"][0]["objectId"]
    slides.presentations().batchUpdate(presentationId=presentation["presentationId"], body={"requests": [{"deleteObject": {"objectId": first_slide}}]}).execute()
    for number, item in enumerate(results, start=1):
        image_url = upload_image(drive, item["screenshot"]) if item["screenshot"] else None
        add_slide(slides, presentation["presentationId"], number, item, image_url)
    return sheet["spreadsheetUrl"], f"https://docs.google.com/presentation/d/{presentation['presentationId']}/edit"

def main():
    companies = read_companies()
    print(f"Scanning {len(companies)} company websites. This may take several minutes.")
    results = []
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=True)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        for number, item in enumerate(companies, start=1):
            print(f"{number}/{len(companies)}: {item['company']}")
            direct_form = item.get("form_url", "")
            results.append(inspect_company(page, item["company"], item["website"], direct_form))
        browser.close()
    print("Creating your combined Google Sheet and Google Slides presentation...")
    sheet_url, slides_url = create_outputs(results)
    print("\nFinished.")
    print("Google Sheet:", sheet_url)
    print("Google Slides:", slides_url)

if __name__ == "__main__":
    main()