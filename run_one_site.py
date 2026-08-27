"""Inspect one public lead form and save the results to Google Sheets and Slides.

This is the small, one-site test version of the Leadform Research Agent.
It never types into or submits a website form.
"""

import argparse
import base64
import json
import re
import time
from pathlib import Path

from google.auth.transport.requests import Request
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload
from playwright.sync_api import sync_playwright


PROJECT_DIR = Path(__file__).resolve().parent
CLIENT_FILE = PROJECT_DIR / "google_client.json"
TOKEN_FILE = PROJECT_DIR / "google_token.json"
SCREENSHOT_DIR = PROJECT_DIR / "screenshots"
SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/presentations",
    "https://www.googleapis.com/auth/drive.file",
]


def safe_name(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", value.lower()).strip("-") or "website"


def google_services():
    if not CLIENT_FILE.exists():
        raise FileNotFoundError("google_client.json is missing from this folder.")
    credentials = None
    if TOKEN_FILE.exists():
        from google.oauth2.credentials import Credentials
        credentials = Credentials.from_authorized_user_file(TOKEN_FILE, SCOPES)
    if not credentials or not credentials.valid:
        if credentials and credentials.expired and credentials.refresh_token:
            credentials.refresh(Request())
        else:
            credentials = InstalledAppFlow.from_client_secrets_file(
                CLIENT_FILE, SCOPES
            ).run_local_server(port=0)
        TOKEN_FILE.write_text(credentials.to_json(), encoding="utf-8")
    return (
        build("sheets", "v4", credentials=credentials),
        build("slides", "v1", credentials=credentials),
        build("drive", "v3", credentials=credentials),
    )


def inspect_form(url: str, company: str):
    SCREENSHOT_DIR.mkdir(exist_ok=True)
    with sync_playwright() as p:
        browser = p.chromium.launch(headless=False)
        page = browser.new_page(viewport={"width": 1440, "height": 1000})
        page.goto(url, wait_until="domcontentloaded", timeout=60000)
        page.wait_for_timeout(2500)
        forms = page.locator("form")
        target = forms.first if forms.count() else page.locator("body")
        field_data = target.locator("input, select, textarea").evaluate_all(
            """elements => elements.filter(el => !['hidden', 'submit', 'button', 'reset', 'image'].includes(el.type)).map(el => {
                const text = node => (node?.innerText || node?.textContent || '').replace(/\\s+/g, ' ').trim();
                const labelledBy = (el.getAttribute('aria-labelledby') || '').split(/\\s+/)
                    .map(id => text(document.getElementById(id))).find(Boolean);
                const directLabel = el.id && document.querySelector(`label[for="${el.id}"]`);
                const parentLabel = el.closest('label');
                // Custom dropdowns often hide a "Search..." input inside a container
                // whose direct sibling label is the visitor-facing field name.
                const dropdown = el.closest('.dropDownDiv');
                const dropdownLabel = text(dropdown?.parentElement?.querySelector(':scope > label'));
                const placeholder = el.getAttribute('placeholder');
                return {
                  label: (text(directLabel) || text(parentLabel) || el.getAttribute('aria-label') || labelledBy ||
                          dropdownLabel || el.getAttribute('data-placeholder') ||
                          (!/^search\\s*\\.*$/i.test(placeholder || '') && placeholder) || el.name || 'Unlabelled field').trim(),
                  type: el.type || el.tagName.toLowerCase(),
                  required: el.required || el.getAttribute('aria-required') === 'true'
                };
            })"""
        )
        seen = set()
        field_data = [field for field in field_data if not (field["label"] in seen or seen.add(field["label"]))]
        screenshot = SCREENSHOT_DIR / f"{safe_name(company)}.png"
        target.screenshot(path=str(screenshot))
        final_url = page.url
        browser.close()
    return final_url, field_data, screenshot


def create_google_outputs(company, website, form_url, fields, screenshot):
    sheets, slides, drive = google_services()
    sheet = sheets.spreadsheets().create(body={
        "properties": {"title": f"Lead-form research — {company}"},
        "sheets": [{"properties": {"title": "Results"}}],
    }).execute()
    headers = ["Company name", "Website", "Form URL", "Form fields"]
    # Each form field goes in its own Sheet cell, one below the other.
    field_names = [field["label"] for field in fields] or ["No fields detected"]
    rows = [[company, website, form_url, field_names[0]]]
    rows.extend([["", "", "", field_name] for field_name in field_names[1:]])
    sheets.spreadsheets().values().update(
        spreadsheetId=sheet["spreadsheetId"], range="Results!A1", valueInputOption="RAW",
        body={"values": [headers, *rows]},
    ).execute()

    uploaded = drive.files().create(
        body={"name": screenshot.name, "mimeType": "image/png"},
        media_body=MediaFileUpload(str(screenshot), mimetype="image/png"),
        fields="id",
    ).execute()
    drive.permissions().create(
        fileId=uploaded["id"], body={"type": "anyone", "role": "reader"}
    ).execute()
    image_url = f"https://drive.google.com/uc?export=download&id={uploaded['id']}"

    presentation = slides.presentations().create(
        body={"title": f"Lead-form research — {company}"}
    ).execute()
    first_slide = presentation["slides"][0]["objectId"]
    requests = [
        {"deleteObject": {"objectId": first_slide}},
        {"createSlide": {"objectId": "formSlide", "slideLayoutReference": {"predefinedLayout": "BLANK"}}},
        {"createShape": {"objectId": "titleBox", "shapeType": "TEXT_BOX", "elementProperties": {
            "pageObjectId": "formSlide", "size": {"width": {"magnitude": 9000000, "unit": "EMU"}, "height": {"magnitude": 500000, "unit": "EMU"}},
            "transform": {"scaleX": 1, "scaleY": 1, "translateX": 250000, "translateY": 150000, "unit": "EMU"}}}},
        {"insertText": {"objectId": "titleBox", "insertionIndex": 0, "text": f"{company} — lead form"}},
        {"createImage": {"objectId": "formImage", "url": image_url, "elementProperties": {
            "pageObjectId": "formSlide", "size": {"width": {"magnitude": 8500000, "unit": "EMU"}, "height": {"magnitude": 5000000, "unit": "EMU"}},
            "transform": {"scaleX": 1, "scaleY": 1, "translateX": 400000, "translateY": 800000, "unit": "EMU"}}}},
    ]
    slides.presentations().batchUpdate(
        presentationId=presentation["presentationId"], body={"requests": requests}
    ).execute()
    # The Sheets API includes a ready-made URL; the Slides API returns an ID,
    # so we build the normal Google Slides address from that ID.
    slides_url = (
        f"https://docs.google.com/presentation/d/"
        f"{presentation['presentationId']}/edit"
    )
    return sheet["spreadsheetUrl"], slides_url


def main():
    parser = argparse.ArgumentParser(description="Inspect one public lead form.")
    parser.add_argument("--company", required=True, help="Company name")
    parser.add_argument("--url", required=True, help="Exact public page containing its form")
    args = parser.parse_args()

    print("Opening the website. The agent will not submit its form.")
    form_url, fields, screenshot = inspect_form(args.url, args.company)
    print(f"Found {len(fields)} field(s). Creating your Google outputs...")
    sheet_url, slides_url = create_google_outputs(args.company, args.url, form_url, fields, screenshot)
    print("\nFinished.")
    print("Google Sheet:", sheet_url)
    print("Google Slides:", slides_url)
    print("Screenshot saved at:", screenshot)


if __name__ == "__main__":
    main()
