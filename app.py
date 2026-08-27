import importlib
import streamlit as st
import pandas as pd
from duckduckgo_search import DDGS
import run_research

st.set_page_config(page_title="Lead Form Researcher", layout="wide")

st.title("📋 Lead Form Research Agent")
st.write("Scan company lead-capture forms, list their fields, and generate Google Sheets & Slides automatically.")

def find_company_url(company_name):
    try:
        with DDGS() as ddgs:
            results = list(ddgs.text(f"{company_name} official website", max_results=1))
            if results:
                return results[0]['href']
    except Exception:
        pass
    return ""

def find_lead_form_url(company_name):
    try:
        with DDGS() as ddgs:
            results = list(ddgs.text(f"{company_name} contact us enquiry lead form", max_results=1))
            if results:
                return results[0]['href']
    except Exception:
        pass
    return ""

# 1. Select Business Category
category_option = st.selectbox(
    "Select Business Category:",
    [
        "Real Estate", "Finance", "Travel & Hospitality", "Health & Wellness",
        "Retail & D2C", "Automotive/Mobility", "B2B & SaaS", "Consumer Electronics",
        "Fashion & Lifestyle", "Politics & Government", "Custom"
    ],
    key="category_select"
)

category = st.text_input("Enter custom business category:", "E-commerce") if category_option == "Custom" else category_option

# 2. Initialize default table data in Session State
if "df_data" not in st.session_state:
    st.session_state["df_data"] = pd.DataFrame({
        "company": [
            "IHCL (Indian Hotels Company Limited)", "Marriott International", 
            "ITC Hotels", "The Oberoi Group", "Radisson Hotel Group India"
        ],
        "website": ["", "", "", "", ""],
        "form_url": ["", "", "", "", ""]
    })

st.subheader("Enter Up to 10 Companies")
st.write("Type company names below. Click **🔍 Auto-Fetch Missing Links** to populate website and lead form URLs.")

edited_df = st.data_editor(
    st.session_state["df_data"],
    num_rows="dynamic",
    width="stretch",
    key="company_editor"
)

col1, col2 = st.columns([1, 1])

with col1:
    if st.button("🔍 Auto-Fetch Missing Links", use_container_width=True):
        companies_list = edited_df.to_dict(orient="records")
        with st.spinner("Searching for website and lead form links..."):
            for row in companies_list:
                comp = row.get("company")
                if comp:
                    # Fetch Website URL if blank
                    web_val = str(row.get("website", "")).strip()
                    if not web_val or web_val.lower() in ("none", "nan"):
                        found_web = find_company_url(comp)
                        if found_web:
                            row["website"] = found_web
                    
                    # Fetch Lead Form URL if blank
                    form_val = str(row.get("form_url", "")).strip()
                    if not form_val or form_val.lower() in ("none", "nan"):
                        found_form = find_lead_form_url(comp)
                        if found_form:
                            row["form_url"] = found_form
                            
                    st.toast(f"Fetched links for {comp}")
        
        st.session_state["df_data"] = pd.DataFrame(companies_list)
        st.rerun()

with col2:
    if st.button("🚀 Run Lead Form Agent", type="primary", use_container_width=True):
        companies_list = edited_df.to_dict(orient="records")
        if not companies_list:
            st.error("Please add at least one company to scan.")
        else:
            df_final = pd.DataFrame(companies_list)
            df_final.to_csv("companies.csv", index=False)
            
            st.info(f"Scanning companies under category: **{category}**...")
            with st.spinner("Automation active: Scanning sites, capturing forms, and writing outputs..."):
                try:
                    importlib.reload(run_research)
                    run_research.main()
                    st.success("Analysis Complete! Check your Google Drive/Sheets for the output links.")
                except Exception as e:
                    st.error(f"An error occurred during execution: {e}")