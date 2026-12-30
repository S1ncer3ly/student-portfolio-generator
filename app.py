import streamlit as st
import os
import pandas as pd

from core.runtime import configure_runtime, logger
from core.config import GLOBAL_THEME_DEFAULT, PAGE_ICON, PAGE_TITLE
from core.data_import import render_data_import
from core.photo_checker import render_photo_check
from core.presentation_generator import render_generation
from core.theme_manager import load_themes, save_themes

configure_runtime()


def render_sidebar():
    with st.sidebar:
        st.header("⚙️ Global Settings")

        source_type = st.radio("Photo Source", ["Local Folder", "Google Drive"], index=0)

        if source_type == "Local Folder":
            root_path = st.text_input("Root Photo Folder Path", placeholder="/Users/name/Desktop/Grade 1")
            folder_id = None
            api_key = None
            drive_service = None
        else:
            root_path = None
            folder_id = st.text_input("Google Drive Folder ID", placeholder="1AbC...xyz")
            api_key = None

            # Check if credentials.json already exists in the project root
            creds_exists = os.path.exists("credentials.json")

            if creds_exists:
                st.info("✅ `credentials.json` found in project folder.")
            else:
                creds_file = st.file_uploader("Upload credentials.json", type="json")
                if creds_file:
                    with open("credentials.json", "wb") as f:
                        f.write(creds_file.getbuffer())
                    st.success("Credentials saved to project folder!")

            # Use session state to persist the drive service across reruns
            if "drive_service" not in st.session_state:
                st.session_state.drive_service = None

            if st.button("Connect to Google Drive"):
                # Use a safer check for secrets to avoid StreamlitAPIException
                has_secrets = False
                try:
                    if "google_auth" in st.secrets:
                        has_secrets = True
                except Exception:
                    pass

                if os.path.exists("credentials.json") or has_secrets:
                    try:
                        from core.utils.google_drive import get_drive_service
                        # Pass secrets if available, otherwise let it look for credentials.json
                        client_config = None
                        if has_secrets:
                            client_config = st.secrets.get("google_auth")

                        st.session_state.drive_service = get_drive_service(client_config)
                        st.success("Connected successfully!")
                    except Exception as e:
                        st.error(f"Connection failed: {e}")
                else:
                    st.error("Please upload `credentials.json` or set `google_auth` secrets (Service Account) in Streamlit Cloud.")

            drive_service = st.session_state.drive_service

        st.divider()
        num_weeks_options = {4: "Video Production", 5: "Design Studio"}
        num_weeks = st.radio("Studio", options=list(num_weeks_options.keys()), format_func=lambda x: num_weeks_options[x], index=0)
        save_destination = st.radio("Save Final PPTs to:", ["Local Computer", "Google Drive"], index=0)

        global_theme = GLOBAL_THEME_DEFAULT
        uploaded_template = st.file_uploader("Upload PPTX Template", type="pptx")
        st.divider()

        with st.expander("🎨 Theme Management"):
            st.write("Map classes to themes")
            current_themes = load_themes()
            # Use a data editor for easy mapping updates
            theme_df = pd.DataFrame(list(current_themes.items()), columns=["Class", "Theme"])
            edited_theme_df = st.data_editor(theme_df, num_rows="dynamic", key="theme_editor")

            if st.button("💾 Save Theme Mappings"):
                updated_themes = {row["Class"]: row["Theme"] for _, row in edited_theme_df.iterrows()}
                if save_themes(updated_themes):
                    st.success("Themes saved successfully!")
                else:
                    st.error("Failed to save themes.")

        st.divider()
        st.warning("⚠️ **Strict Naming Required:** Photos must be named exactly `STUDENT NAME_W1.heic`, `.jpg`, `.jpeg`, or `.png` etc.")
    return root_path, folder_id, api_key, drive_service, save_destination, global_theme, uploaded_template, num_weeks


def main():
    st.set_page_config(page_title=PAGE_TITLE, page_icon=PAGE_ICON, layout="wide")
    st.title("🎓 Student Portfolio Generator")
    st.markdown("Automate your student presentations. **Strict Naming Mode Enabled.**")

    root_path, folder_id, api_key, drive_service, save_destination, global_theme, uploaded_template, num_weeks = render_sidebar()
    tab1, tab2, tab3 = st.tabs(["📥 Data Import", "✅ Pre-Flight Check", "🚀 Generation"])

    with tab1:
        uploaded_data, dataframe, mapping = render_data_import()
    with tab2:
        render_photo_check(root_path, folder_id, api_key, drive_service, uploaded_data, dataframe, mapping.get("name"), num_weeks)
    with tab3:
        render_generation(root_path, folder_id, api_key, drive_service, save_destination, uploaded_template, uploaded_data, dataframe, mapping, global_theme, num_weeks)


if __name__ == "__main__":
    try:
        main()
    except Exception:
        logger.exception("Unhandled error in Streamlit script")
        st.error("The app hit an unexpected error. Details were written to portfolio_generator.log.")
        raise
