import os
import re
import shutil
import threading

import pandas as pd
import streamlit as st
from pptx import Presentation

from core.config import COORD_MAP
from core.runtime import get_logger
from core.utils.portfolio_helpers import convert_heic_to_jpg, replace_text_recursive
from core.utils.google_drive import (
    get_all_photos_from_weeks,
    get_all_photos_from_weeks_oauth,
    download_public_file,
    get_drive_service,
    create_drive_folder,
    upload_drive_file,
    upload_as_google_slides,
    delete_drive_file,
    delete_file_by_name,
    get_slides_service,
    insert_video_at_fixed_coords,
    clear_drive_folder
)
from core.theme_manager import get_theme_for_class

logger = get_logger()


def safe_presentation_filename(student_name, index):
    """Build a filesystem-safe PPTX name from a student name."""
    cleaned = re.sub(r"[^\w.\- ]+", "_", str(student_name).strip(), flags=re.UNICODE)
    cleaned = cleaned.replace(" ", "_").strip("._")
    if not cleaned:
        cleaned = f"student_{index}"
    return f"{cleaned}.pptx"

def remove_photo_placeholders(slide):
    for shape in list(slide.shapes):
        if shape.is_placeholder and shape.placeholder_format.type == 18:
            element = shape._element
            element.getparent().remove(element)

def find_video_file(drive_service, folder_id, student_name, pattern="_W5", folder_name_keywords=["Week 5", "Week5"]):
    """
    Searches for a video file in a specific folder with a given pattern.
    Returns the file_id if found, else None.
    """
    try:
        # 1. Find the target folder
        query = f"'{folder_id}' in parents and ({' or '.join([f'name contains \"{kw}\"' for kw in folder_name_keywords])}) and mimeType='application/vnd.google-apps.folder' and trashed = false"
        results = drive_service.files().list(q=query, fields="files(id, name)", supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
        folders = results.get('files', [])

        target_folder_id = None
        if folders:
            target_folder_id = folders[0]['id']
        else:
            # Fallback: search in the root folder_id provided
            target_folder_id = folder_id

        # 2. Find the video file
        video_query = f"'{target_folder_id}' in parents and name contains '{student_name}{pattern}' and trashed = false"
        results = drive_service.files().list(q=video_query, fields="files(id, name)", supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
        files = results.get('files', [])

        for file in files:
            name = file['name'].lower()
            if any(name.endswith(ext) for ext in ['.mp4', '.mov', '.avi', '.mkv', '.webm']):
                return file['id']

        return None
    except Exception as e:
        return None

def process_single_student(index, row, mapping, root_path, folder_id, api_key, save_destination, global_theme, template_path, files_map, files_map_lower, stop_event, num_weeks, client_config, output_folder_id):
    """
    Worker function to generate a single student's presentation.
    Returns a dictionary with the result and logs.
    """
    logs = []
    name = str(row[mapping["name"]]).strip()
    logger.info("Starting generation for student %s (index=%s)", name, index)

    try:
        if stop_event.is_set():
            return {"name": name, "success": False, "logs": ["🛑 Stopped by user."], "error": "Stopped"}

        # Setup Drive Service if needed
        drive_service = None
        if folder_id:
            if not api_key:
                try:
                    drive_service = get_drive_service(client_config)
                except Exception as e:
                    return {"name": name, "success": False, "logs": [f"❌ Drive Auth failed: {e}"], "error": str(e)}

        # Template and text replacement
        presentation = Presentation(template_path)
        student_class = str(row[mapping["class"]])
        section = str(row[mapping["section"]])

        # Theme mapping:
        # 1. Check if a specific theme is provided in the data column
        # 2. Otherwise, lookup theme based on class from theme_manager
        # 3. Fallback to global_theme
        theme_column = mapping["theme"]
        if theme_column and pd.notna(row[theme_column]):
            theme = str(row[theme_column])
            logs.append(f"ℹ️ {name}: Using theme from data column: {theme}")
        else:
            theme = get_theme_for_class(student_class)
            logs.append(f"ℹ️ {name}: Class '{student_class}' looked up. Result: {theme}")
            if theme == "Default_Theme":
                theme = global_theme
                logs.append(f"ℹ️ {name}: Falling back to global theme: {theme}")

        replacements = {"{{NAME}}": name, "{{CLASS}}": student_class, "{{SECTION}}": section, "{{THEME}}": theme}
        logs.append(f"⚙️ {name}: Applying replacements: {replacements}")
        replace_text_recursive(presentation.slides[1].shapes, replacements)

        for week in range(1, num_weeks + 1):
            if stop_event.is_set():
                return {"name": name, "success": False, "logs": ["🛑 Stopped by user."], "error": "Stopped"}

            slide_index = week + 2
            slide = presentation.slides[slide_index - 1]
            remove_photo_placeholders(slide)

            photo_filename = None
            for ext in ['.heic', '.jpg', '.jpeg', '.png']:
                expected_filename = f"{name}_W{week}{ext}"
                if drive_service:
                    if files_map.get(expected_filename) or files_map_lower.get(expected_filename.lower()):
                        photo_filename = expected_filename
                        break
                elif folder_id and api_key:
                    if files_map.get(expected_filename) or files_map_lower.get(expected_filename.lower()):
                        photo_filename = expected_filename
                        break
                elif root_path:
                    local_path = os.path.join(root_path, f"Week {week}", expected_filename)
                    if os.path.exists(local_path):
                        photo_filename = expected_filename
                        break

            photo_path = None
            if photo_filename:
                if drive_service:
                    file_id = files_map.get(photo_filename) or files_map_lower.get(photo_filename.lower())
                    temp_file = f"temp_{index}_{week}_{photo_filename}"
                    logs.append(f"⏳ {name} W{week}: Downloading (OAuth)...")
                    import io
                    from googleapiclient.http import MediaIoBaseDownload
                    try:
                        request = drive_service.files().get_media(fileId=file_id)
                        with io.FileIO(temp_file, 'wb') as fh:
                            downloader = MediaIoBaseDownload(fh, request)
                            done = False
                            while not done:
                                _, done = downloader.next_chunk()
                        photo_path = temp_file
                    except Exception as e:
                        logs.append(f"❌ {name} W{week}: OAuth Download failed ({e})")
                elif folder_id and api_key:
                    file_id = files_map.get(photo_filename) or files_map_lower.get(photo_filename.lower())
                    temp_file = f"temp_{index}_{week}_{photo_filename}"
                    logs.append(f"⏳ {name} W{week}: Downloading (API Key)...")
                    success, error = download_public_file(file_id, api_key, temp_file)
                    if success:
                        photo_path = temp_file
                    else:
                        logs.append(f"❌ {name} W{week}: Download failed ({error})")
                elif root_path:
                    photo_path = os.path.join(root_path, f"Week {week}", photo_filename)
            else:
                logs.append(f"❌ {name} W{week}: Not found.")

            if photo_path:
                ext = os.path.splitext(photo_path)[1].lower()
                temp_jpg = f"temp_{index}_{week}.jpg"

                if ext == '.heic':
                    logs.append(f"⚙️ {name} W{week}: Converting HEIC to JPG...")
                    conversion_errors = []
                    if convert_heic_to_jpg(photo_path, temp_jpg, conversion_errors):
                        final_photo = temp_jpg
                    else:
                        detail = conversion_errors[0] if conversion_errors else "Unknown conversion error"
                        logs.append(f"❌ {name} W{week}: Conversion failed ({detail}).")
                        final_photo = None
                elif ext in ['.jpg', '.jpeg']:
                    final_photo = photo_path
                elif ext == '.png':
                    final_photo = photo_path
                else:
                    logs.append(f"❌ {name} W{week}: Unsupported format {ext}")
                    final_photo = None

                if final_photo:
                    try:
                        left, top, width, height = COORD_MAP[slide_index]
                        slide.shapes.add_picture(final_photo, left, top, width, height)
                        logs.append(f"✅ {name} W{week}: Added to slide.")
                    except Exception as photo_error:
                        logger.exception("Failed to add photo for %s week %s", name, week)
                        logs.append(f"❌ {name} W{week}: Could not add photo ({photo_error}).")

                if os.path.exists(temp_jpg):
                    os.remove(temp_jpg)
                if photo_path.startswith("temp_") and os.path.exists(photo_path):
                    os.remove(photo_path)

        # SAVE AND UPLOAD
        filename = safe_presentation_filename(name, index)
        temp_pptx = f"temp_{index}.pptx"
        presentation.save(temp_pptx)

        if save_destination == "Google Drive":
            if not drive_service:
                drive_service = get_drive_service(client_config)

            logs.append(f"📤 {name}: Uploading to Drive...")

            if output_folder_id:
                # Remove existing files with the same name to avoid duplicates
                delete_file_by_name(drive_service, output_folder_id, filename)

                try:
                    n_weeks = int(num_weeks)
                except (ValueError, TypeError):
                    n_weeks = num_weeks

                if 'n_weeks' in locals() and n_weeks in [4, 5]:
                    logs.append(f"🎥 {name}: Processing special studio additions... (num_weeks={n_weeks})")

                    try:
                        conv_success, conv_id = upload_as_google_slides(drive_service, temp_pptx, output_folder_id, filename)

                        if conv_success:
                            logs.append(f"✅ {name}: Uploaded and converted to Google Slides (ID: {conv_id}).")
                            slides_service = get_slides_service(drive_service)

                            if n_weeks == 4:
                                logs.append(f"🔍 {name}: Searching for video {name}_W5...")
                                video_id_w5 = find_video_file(drive_service, folder_id, name, pattern="_W5")

                                if video_id_w5:
                                    logs.append(f"✅ {name}: Found Week 5 video (ID: {video_id_w5}). Inserting into slide 7...")
                                    slide_index_w5 = 7
                                    coords_w5 = COORD_MAP.get(slide_index_w5)
                                    if coords_w5:
                                        success_ins, err_ins = insert_video_at_fixed_coords(slides_service, conv_id, slide_index_w5 - 1, video_id_w5, coords_w5)
                                        if success_ins:
                                            logs.append(f"✅ {name}: Week 5 video inserted into slide 7 successfully.")
                                        else:
                                            logs.append(f"❌ {name}: Failed to insert Week 5 video into slide 7. Error: {err_ins}")
                                    else:
                                        logs.append(f"❌ {name}: Coordinates not found for slide 7 in COORD_MAP.")
                                else:
                                    logs.append(f"❌ {name}: Week 5 video file not found (Expected {name}_W5).")
                        else:
                            logs.append(f"❌ {name}: Failed to upload as Google Slides.")

                        logs.append(f"🔍 {name}: Searching for self-reflection video {name}_S1...")
                        video_id_s1 = find_video_file(drive_service, folder_id, name, pattern="_S1", folder_name_keywords=["Self Reflection"])

                        if video_id_s1:
                            logs.append(f"✅ {name}: Found self-reflection video (ID: {video_id_s1}). Inserting into slide 8...")
                            slide_index_s1 = 8
                            coords_s1 = (2979000, 1602300, 12330000, 7082400)
                            success_ins_s1, err_ins_s1 = insert_video_at_fixed_coords(slides_service, conv_id, slide_index_s1 - 1, video_id_s1, coords_s1)
                            if success_ins_s1:
                                logs.append(f"✅ {name}: Self-reflection video inserted into slide 8 successfully.")
                            else:
                                logs.append(f"❌ {name}: Failed to insert self-reflection video into slide 8. Error: {err_ins_s1}")
                        else:
                            logs.append(f"❌ {name}: Self-reflection video file not found in 'Self Reflection' folder (Expected {name}_S1).")

                    except Exception as ve:
                        logs.append(f"💥 {name}: Video insertion error - {ve}")

            else:
                success, err = upload_drive_file(drive_service, temp_pptx, output_folder_id, filename)
                if success:
                    logs.append(f"✅ {name}: Uploaded successfully.")
                else:
                    logs.append(f"❌ {name}: Upload failed ({err})")

            if os.path.exists(temp_pptx):
                os.remove(temp_pptx)
        else:
            output_folder = os.path.join(root_path, "Finished_PPTs") if root_path else "Finished_PPTs"
            if not os.path.exists(output_folder):
                os.makedirs(output_folder, exist_ok=True)

            save_path = os.path.join(output_folder, filename)
            if os.path.exists(save_path):
                os.remove(save_path)
            shutil.move(temp_pptx, save_path)
            logs.append(f"✅ {name}: Saved locally.")

        logger.info("Finished generation for student %s", name)
        return {"name": name, "success": True, "logs": logs, "error": None}

    except Exception as error:
        logger.exception("Critical error while generating presentation for %s", name)
        return {"name": name, "success": False, "logs": logs + [f"💥 Critical Error - {error}"], "error": str(error)}


def generate_presentations(root_path, folder_id, api_key, drive_service, save_destination, template_path, dataframe, mapping, global_theme, num_weeks):
    try:
        _generate_presentations(
            root_path, folder_id, api_key, drive_service, save_destination,
            template_path, dataframe, mapping, global_theme, num_weeks
        )
    except Exception as error:
        logger.exception("Generation failed before or during the student loop")
        st.error(f"Generation stopped because of an unexpected error: {error}")
        st.info("Details were written to portfolio_generator.log.")


def _generate_presentations(root_path, folder_id, api_key, drive_service, save_destination, template_path, dataframe, mapping, global_theme, num_weeks):
    # 1. Determine Output Destination
    if save_destination != "Google Drive":
        output_folder = os.path.join(root_path, "Finished_PPTs") if root_path else "Finished_PPTs"
        if not os.path.exists(output_folder):
            os.makedirs(output_folder, exist_ok=True)
    elif not drive_service:
        st.error("Drive service not authenticated. Please connect to Google Drive first.")
        return

    # --- STRICT FOLDER MANAGEMENT ---
    final_output_folder_id = None
    if save_destination == "Google Drive":
        st.info("⚙️ Synchronizing 'Finished_PPTs' folder...")
        # 1. Try to find the folder
        query = f"name = 'Finished_PPTs' and '{folder_id}' in parents and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
        results = drive_service.files().list(q=query, fields="files(id)", supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
        folders = results.get('files', [])

        if folders:
            # Use the first one found
            final_output_folder_id = folders[0]['id']
            st.info(f"Found existing folder (ID: {final_output_folder_id}).")
            # Removed: clear_drive_folder(drive_service, final_output_folder_id)
            st.success("✅ Folder linked successfully.")
        else:
            # Create a brand new one
            st.info("Creating new 'Finished_PPTs' folder...")
            final_output_folder_id = create_drive_folder(drive_service, "Finished_PPTs", folder_id)
            if final_output_folder_id:
                st.success(f"✅ Folder created (ID: {final_output_folder_id}).")
            else:
                st.error("❌ Failed to create output folder.")
                return
    # --------------------------------

    # Get client config for parallel workers
    client_config = {}
    try:
        client_config = st.secrets.get("google_auth", {})
    except Exception:
        pass

    progress_bar = st.progress(0)
    status_text = st.empty()
    log_area = st.expander("Detailed Generation Log", expanded=True)

    files_map = {}
    if drive_service:
        st.info("Scanning Google Drive (OAuth) sub-folders for photos...")
        files_map = get_all_photos_from_weeks_oauth(drive_service, folder_id)
    elif folder_id and api_key:
        st.info("Scanning Google Drive (API Key) sub-folders for photos...")
        files_map = get_all_photos_from_weeks(folder_id, api_key)

    files_map_lower = {k.lower(): v for k, v in files_map.items()} if files_map else {}

    stop_event = threading.Event()

    tasks = []
    for index, row in dataframe.iterrows():
        tasks.append((
            index, row, mapping, root_path, folder_id, api_key,
            save_destination, global_theme, template_path,
            files_map, files_map_lower, stop_event, num_weeks, client_config,
            final_output_folder_id # Pass the fixed folder ID to workers
        ))

    completed_count = 0
    success_count = 0
    failed_count = 0
    total_students = len(dataframe)
    logger.info("Starting generation for %s students", total_students)

    # Sequential generation keeps peak memory bounded and avoids native HEIC
    # decoder crashes that can kill the whole Streamlit process when photos
    # are decoded on many threads at once.
    for task in tasks:
        student_name = str(task[1][mapping["name"]])
        if st.session_state.get("stop_generation", False):
            stop_event.set()

        try:
            result = process_single_student(*task)
        except Exception as e:
            logger.exception("Unhandled error while generating %s", student_name)
            result = {
                "name": student_name,
                "success": False,
                "logs": [f"💥 Critical Error - {e}"],
                "error": str(e),
            }

        completed_count += 1
        status_text.text(f"Processed {completed_count}/{total_students}: {result['name']}...")

        for log in result["logs"]:
            log_area.write(log)
            logger.info("%s", log)

        if result["success"]:
            success_count += 1
        else:
            failed_count += 1
            st.error(f"Skipped {result['name']}: {result['error']}")

        if total_students:
            progress_bar.progress(completed_count / total_students)

        if stop_event.is_set():
            break

    if not st.session_state.get("stop_generation", False):
        status_text.success(
            f"🎉 Done! {success_count} presentations created"
            + (f", {failed_count} skipped." if failed_count else ".")
        )
        logger.info("Generation complete: %s succeeded, %s skipped", success_count, failed_count)
    else:
        status_text.info("Generation process was stopped.")
        logger.info("Generation stopped by user after %s students", completed_count)

def render_generation(root_path, folder_id, api_key, drive_service, save_destination, uploaded_template, uploaded_data, dataframe, mapping, global_theme, num_weeks):
    st.subheader("Step 3: Generation")

    if uploaded_template is None:
        st.warning("Please upload a PPTX template first!")
        return

    if dataframe is None:
        st.warning("Please import student data first!")
        return

    template_path = "template.pptx"
    with open(template_path, "wb") as f:
        f.write(uploaded_template.getbuffer())

    # --- Action Buttons Row ---
    col1, col2, col3 = st.columns(3)

    with col1:
        generate_btn = st.button("🚀 Generate Presentations", use_container_width=True)
    with col2:
        clean_btn = st.button("🧹 Clean Folder", use_container_width=True)
    with col3:
        stop_btn = st.button("🛑 Stop Generation", use_container_width=True)

    if generate_btn:
        st.session_state.stop_generation = False
        try:
            generate_presentations(root_path, folder_id, api_key, drive_service, save_destination, template_path, dataframe, mapping, global_theme, num_weeks)
        except Exception as error:
            logger.exception("Generate button handler failed")
            st.error(f"Generation failed: {error}")
            st.info("Details were written to portfolio_generator.log.")

    if clean_btn:
        if save_destination == "Google Drive":
            if not drive_service:
                st.error("Drive service not authenticated. Please connect to Google Drive first.")
            else:
                st.info("⚙️ Cleaning 'Finished_PPTs' folder...")
                query = f"name = 'Finished_PPTs' and '{folder_id}' in parents and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
                results = drive_service.files().list(q=query, fields="files(id)", supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
                folders = results.get('files', [])
                if folders:
                    final_output_folder_id = folders[0]['id']
                    clear_drive_folder(drive_service, final_output_folder_id)
                    st.success(f"✅ Folder cleared (ID: {final_output_folder_id}).")
                else:
                    st.warning("No 'Finished_PPTs' folder found to clean.")
        else:
            output_folder = os.path.join(root_path, "Finished_PPTs") if root_path else "Finished_PPTs"
            if os.path.exists(output_folder):
                import shutil
                shutil.rmtree(output_folder)
                os.makedirs(output_folder, exist_ok=True)
                st.success(f"✅ Local folder {output_folder} cleaned.")
            else:
                st.warning("No local 'Finished_PPTs' folder found to clean.")

    if stop_btn:
        st.session_state.stop_generation = True
        st.warning("Stopping generation... Please wait for current workers to finish.")
