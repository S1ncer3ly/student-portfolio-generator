import gc
import os
import zipfile

import pandas as pd
import streamlit as st
from pptx import Presentation

from core.config import COORD_MAP
from core.runtime import log_memory, logger, release_memory
from core.theme_manager import get_theme_for_class
from core.utils.google_drive import (
    clear_drive_folder,
    create_drive_folder,
    delete_file_by_name,
    download_public_file,
    get_all_photos_from_weeks,
    get_all_photos_from_weeks_oauth,
    get_drive_service,
    resolve_google_auth_config,
    SERVICE_ACCOUNT_QUOTA_MESSAGE,
    is_storage_quota_error,
    get_slides_service,
    insert_video_at_fixed_coords,
    upload_as_google_slides,
    upload_drive_file,
)
from core.utils.portfolio_helpers import PHOTO_EXTENSIONS, prepare_slide_photo, replace_text_recursive
OUTPUT_ZIP_NAME = "Finished_PPTs.zip"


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
        query = f"'{folder_id}' in parents and ({' or '.join([f'name contains \"{kw}\"' for kw in folder_name_keywords])}) and mimeType='application/vnd.google-apps.folder' and trashed = false"
        results = drive_service.files().list(q=query, fields="files(id, name)", supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
        folders = results.get('files', [])

        if folders:
            target_folder_id = folders[0]['id']
        else:
            target_folder_id = folder_id

        video_query = f"'{target_folder_id}' in parents and name contains '{student_name}{pattern}' and trashed = false"
        results = drive_service.files().list(q=video_query, fields="files(id, name)", supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
        files = results.get('files', [])

        for file in files:
            name = file['name'].lower()
            if any(name.endswith(ext) for ext in ['.mp4', '.mov', '.avi', '.mkv', '.webm']):
                return file['id']

        return None
    except Exception:
        return None


def find_week_photo_filename(student_name, week, root_path=None, files_map=None, files_map_lower=None):
    """Find a weekly photo by student name. Matching is case-insensitive.

    The real image format is determined later from file content, so a .jpg
    name may still be MPO, PNG, or another container.
    """
    stem = f"{student_name}_W{week}"
    candidates = [f"{stem}{ext}" for ext in PHOTO_EXTENSIONS]

    if files_map is not None:
        for expected in candidates:
            if expected in files_map:
                return expected
            lowered = expected.lower()
            if files_map_lower and lowered in files_map_lower:
                for original in files_map:
                    if original.lower() == lowered:
                        return original
        stem_lower = stem.lower()
        for original in files_map:
            if os.path.splitext(original)[0].lower() == stem_lower:
                return original
        return None

    if root_path:
        folder = os.path.join(root_path, f"Week {week}")
        if os.path.isdir(folder):
            wanted = {candidate.lower() for candidate in candidates}
            stem_lower = stem.lower()
            for filename in os.listdir(folder):
                base, _ext = os.path.splitext(filename)
                if filename.lower() in wanted or base.lower() == stem_lower:
                    return filename
    return None


def _safe_remove(path):
    try:
        if path and os.path.exists(path):
            os.remove(path)
    except OSError as error:
        logger.warning("Could not remove %s: %s", path, error)


def _local_output_folder(root_path):
    return os.path.join(root_path, "Finished_PPTs") if root_path else "Finished_PPTs"


def _zip_finished_presentations(output_folder, zip_path):
    """Write a zip on disk, adding one PPTX at a time so the archive is never built in RAM."""
    tmp_zip = f"{zip_path}.tmp"
    _safe_remove(tmp_zip)
    with zipfile.ZipFile(tmp_zip, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        for filename in sorted(os.listdir(output_folder)):
            if not filename.lower().endswith(".pptx"):
                continue
            archive.write(os.path.join(output_folder, filename), arcname=filename)
    os.replace(tmp_zip, zip_path)
    return zip_path


def process_single_student(
    index,
    row,
    mapping,
    root_path,
    folder_id,
    api_key,
    save_destination,
    global_theme,
    template_path,
    files_map,
    files_map_lower,
    stop_event,
    num_weeks,
    client_config,
    output_folder_id,
    drive_service=None,
):
    """
    Generate one student's presentation, write it to disk, and release image memory.
    Returns a dictionary with the result and logs.
    """
    logs = []
    name = str(row[mapping["name"]]).strip()
    presentation = None
    temp_pptx = f"temp_{index}.pptx"

    try:
        if stop_event is not None and stop_event.is_set():
            return {"name": name, "success": False, "logs": ["🛑 Stopped by user."], "error": "Stopped"}

        if folder_id and not api_key and drive_service is None:
            try:
                drive_service = get_drive_service(client_config)
            except Exception as e:
                return {"name": name, "success": False, "logs": [f"❌ Drive Auth failed: {e}"], "error": str(e)}

        presentation = Presentation(template_path)
        student_class = str(row[mapping["class"]])
        section = str(row[mapping["section"]])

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
            if stop_event is not None and stop_event.is_set():
                return {"name": name, "success": False, "logs": ["🛑 Stopped by user."], "error": "Stopped"}

            slide_index = week + 2
            slide = presentation.slides[slide_index - 1]
            remove_photo_placeholders(slide)

            photo_filename = None
            if drive_service or (folder_id and api_key):
                photo_filename = find_week_photo_filename(
                    name, week, files_map=files_map, files_map_lower=files_map_lower
                )
            elif root_path:
                photo_filename = find_week_photo_filename(name, week, root_path=root_path)

            photo_path = None
            downloaded_temp = None
            if photo_filename:
                if drive_service:
                    file_id = files_map.get(photo_filename) or files_map_lower.get(photo_filename.lower())
                    downloaded_temp = f"temp_{index}_{week}_{photo_filename}"
                    logs.append(f"⏳ {name} W{week}: Downloading (OAuth)...")
                    import io
                    from googleapiclient.http import MediaIoBaseDownload
                    try:
                        request = drive_service.files().get_media(fileId=file_id, supportsAllDrives=True)
                        with io.FileIO(downloaded_temp, "wb") as fh:
                            downloader = MediaIoBaseDownload(fh, request)
                            done = False
                            while not done:
                                _, done = downloader.next_chunk()
                        photo_path = downloaded_temp
                    except Exception as e:
                        logs.append(f"❌ {name} W{week}: OAuth Download failed ({e})")
                elif folder_id and api_key:
                    file_id = files_map.get(photo_filename) or files_map_lower.get(photo_filename.lower())
                    downloaded_temp = f"temp_{index}_{week}_{photo_filename}"
                    logs.append(f"⏳ {name} W{week}: Downloading (API Key)...")
                    success, error = download_public_file(file_id, api_key, downloaded_temp)
                    if success:
                        photo_path = downloaded_temp
                    else:
                        logs.append(f"❌ {name} W{week}: Download failed ({error})")
                elif root_path:
                    photo_path = os.path.join(root_path, f"Week {week}", photo_filename)
            else:
                logs.append(f"❌ {name} W{week}: Not found.")

            if photo_path:
                temp_jpg = f"temp_{index}_{week}.jpg"
                logs.append(f"⚙️ {name} W{week}: Preparing slide photo...")
                conversion_errors = []
                if prepare_slide_photo(photo_path, temp_jpg, conversion_errors):
                    left, top, width, height = COORD_MAP[slide_index]
                    slide.shapes.add_picture(temp_jpg, left, top, width, height)
                    logs.append(f"✅ {name} W{week}: Added to slide.")
                else:
                    detail = conversion_errors[0] if conversion_errors else "Unknown conversion error"
                    logs.append(f"❌ {name} W{week}: Photo preparation failed ({detail}).")

                _safe_remove(temp_jpg)
                if downloaded_temp:
                    _safe_remove(downloaded_temp)
                release_memory()

        filename = f"{name.replace(' ', '_')}.pptx"
        presentation.save(temp_pptx)
        presentation = None
        release_memory()

        if save_destination == "Google Drive":
            if not drive_service:
                drive_service = get_drive_service(client_config)

            logs.append(f"📤 {name}: Uploading to Drive...")

            if output_folder_id:
                delete_file_by_name(drive_service, output_folder_id, filename)

                try:
                    n_weeks = int(num_weeks)
                except (ValueError, TypeError):
                    n_weeks = num_weeks

                if n_weeks in [4, 5]:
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
                            logs.append(f"❌ {name}: Failed to upload as Google Slides ({conv_id}).")
                            if is_storage_quota_error(conv_id) or conv_id == SERVICE_ACCOUNT_QUOTA_MESSAGE:
                                return {"name": name, "success": False, "logs": logs, "error": SERVICE_ACCOUNT_QUOTA_MESSAGE}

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
                        logger.exception("Video insertion failed for %s", name)

            else:
                success, err = upload_drive_file(drive_service, temp_pptx, output_folder_id, filename)
                if success:
                    logs.append(f"✅ {name}: Uploaded successfully.")
                else:
                    logs.append(f"❌ {name}: Upload failed ({err})")
                    if is_storage_quota_error(err) or err == SERVICE_ACCOUNT_QUOTA_MESSAGE:
                        return {"name": name, "success": False, "logs": logs, "error": SERVICE_ACCOUNT_QUOTA_MESSAGE}

            _safe_remove(temp_pptx)
        else:
            output_folder = _local_output_folder(root_path)
            os.makedirs(output_folder, exist_ok=True)

            save_path = os.path.join(output_folder, filename)
            if os.path.exists(save_path):
                os.remove(save_path)
            os.replace(temp_pptx, save_path)
            logs.append(f"✅ {name}: Saved locally.")

        logger.info("Finished student %s", name)
        return {"name": name, "success": True, "logs": logs, "error": None}

    except Exception as error:
        logger.exception("Generation failed for %s", name)
        return {"name": name, "success": False, "logs": logs + [f"💥 Critical Error - {error}"], "error": str(error)}
    finally:
        presentation = None
        _safe_remove(temp_pptx)
        release_memory()


def generate_presentations(root_path, folder_id, api_key, drive_service, save_destination, template_path, dataframe, mapping, global_theme, num_weeks):
    if save_destination != "Google Drive":
        output_folder = _local_output_folder(root_path)
        os.makedirs(output_folder, exist_ok=True)
    elif not drive_service:
        st.error("Drive service not authenticated. Please connect to Google Drive first.")
        return

    final_output_folder_id = None
    if save_destination == "Google Drive":
        st.info("⚙️ Synchronizing 'Finished_PPTs' folder...")
        query = f"name = 'Finished_PPTs' and '{folder_id}' in parents and mimeType = 'application/vnd.google-apps.folder' and trashed = false"
        results = drive_service.files().list(q=query, fields="files(id)", supportsAllDrives=True, includeItemsFromAllDrives=True).execute()
        folders = results.get('files', [])

        if folders:
            final_output_folder_id = folders[0]['id']
            st.info(f"Found existing folder (ID: {final_output_folder_id}).")
            st.success("✅ Folder linked successfully.")
        else:
            st.info("Creating new 'Finished_PPTs' folder...")
            final_output_folder_id = create_drive_folder(drive_service, "Finished_PPTs", folder_id)
            if final_output_folder_id:
                st.success(f"✅ Folder created (ID: {final_output_folder_id}).")
            else:
                st.error("❌ Failed to create output folder.")
                st.info("If Google Drive reported a storage quota error, choose 'Local Computer' as the save destination. Reading shared folders still works.")
                return

    client_config = resolve_google_auth_config() or {}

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

    total_students = len(dataframe)
    completed_count = 0
    failed_students = []
    log_memory(f"Starting generation for {total_students} students")

    # One student at a time: Community Cloud memory is too small to decode a
    # whole class of iPhone photos and 10 MB templates in parallel.
    for index, row in dataframe.iterrows():
        if st.session_state.get("stop_generation", False):
            break

        student_name = str(row[mapping["name"]]).strip()
        status_text.text(f"Processing {completed_count + 1}/{total_students}: {student_name}...")
        log_memory(f"Generating {student_name}")

        try:
            result = process_single_student(
                index,
                row,
                mapping,
                root_path,
                folder_id,
                api_key,
                save_destination,
                global_theme,
                template_path,
                files_map,
                files_map_lower,
                None,
                num_weeks,
                client_config,
                final_output_folder_id,
                drive_service,
            )
        except Exception as error:
            logger.exception("Unhandled error while generating %s", student_name)
            result = {
                "name": student_name,
                "success": False,
                "logs": [f"💥 Critical Error - {error}"],
                "error": str(error),
            }

        completed_count += 1
        for log in result["logs"]:
            log_area.write(log)
            logger.info(log)

        if not result["success"]:
            failed_students.append(result["name"])
            st.error(f"Skipped {result['name']}: {result['error']}")

        progress_bar.progress(completed_count / total_students if total_students else 1.0)
        release_memory()

    if save_destination != "Google Drive":
        output_folder = _local_output_folder(root_path)
        zip_path = os.path.join(output_folder, OUTPUT_ZIP_NAME)
        try:
            _zip_finished_presentations(output_folder, zip_path)
            st.session_state.generated_zip_path = zip_path
            log_memory(f"Wrote download zip {zip_path}")
        except Exception as error:
            logger.exception("Could not build download zip")
            st.warning(f"Presentations were saved, but the download zip could not be created: {error}")

    succeeded = completed_count - len(failed_students)
    if st.session_state.get("stop_generation", False):
        status_text.info("Generation process was stopped.")
    elif failed_students:
        status_text.warning(
            f"Finished with issues: {succeeded} succeeded, {len(failed_students)} skipped."
        )
        st.error("Skipped students: " + ", ".join(failed_students))
    else:
        status_text.success(f"🎉 Done! {succeeded} presentations created.")
    log_memory("Generation run complete")


def _download_generated_zip():
    zip_path = st.session_state.get("generated_zip_path")
    if not zip_path or not os.path.exists(zip_path):
        raise FileNotFoundError("No generated zip is available yet.")
    return open(zip_path, "rb")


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

    col1, col2, col3 = st.columns(3)

    with col1:
        generate_btn = st.button("🚀 Generate Presentations", width="stretch")
    with col2:
        clean_btn = st.button("🧹 Clean Folder", width="stretch")
    with col3:
        stop_btn = st.button("🛑 Stop Generation", width="stretch")

    if generate_btn:
        st.session_state.stop_generation = False
        try:
            generate_presentations(root_path, folder_id, api_key, drive_service, save_destination, template_path, dataframe, mapping, global_theme, num_weeks)
        except Exception as error:
            logger.exception("Generation run failed")
            st.error(f"Generation stopped because of an unexpected error: {error}")

    zip_path = st.session_state.get("generated_zip_path")
    if save_destination != "Google Drive" and zip_path and os.path.exists(zip_path):
        st.download_button(
            label="📥 Download Finished Presentations (ZIP)",
            data=_download_generated_zip,
            file_name=OUTPUT_ZIP_NAME,
            mime="application/zip",
            width="stretch",
        )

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
            output_folder = _local_output_folder(root_path)
            if os.path.exists(output_folder):
                import shutil
                shutil.rmtree(output_folder)
                os.makedirs(output_folder, exist_ok=True)
                st.session_state.generated_zip_path = None
                st.success(f"✅ Local folder {output_folder} cleaned.")
            else:
                st.warning("No local 'Finished_PPTs' folder found to clean.")

    if stop_btn:
        st.session_state.stop_generation = True
        st.warning("Stopping generation... Please wait for the current student to finish.")
