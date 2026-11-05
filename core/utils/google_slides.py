import streamlit as st
from googleapiclient.discovery import build

def get_slides_service(drive_service):
    """
    Uses the credentials from the drive_service to create a Google Slides service.
    """
    return build('slides', 'v1', credentials=drive_service._http.credentials)

def insert_video_at_fixed_coords(slides_service, presentation_id, slide_index, video_file_id, coords):
    """
    Inserts a video from Drive into a slide using fixed coordinates (left, top, width, height).
    Coords are in EMUs (from COORD_MAP).
    Returns (True, None) on success, or (False, error_message) on failure.
    """
    try:
        import uuid
        import traceback
        unique_id = f"video_{uuid.uuid4().hex[:8]}"

        # Coordinate conversion: python-pptx EMUs to Google Slides API units.
        # 1 EMU = 1/914400 inch.
        # Google Slides API 'size' and 'transform' use 'points' (1/72 inch).
        # Conversion factor: EMUs to Points = EMU / (914400 / 72) = EMU / 12700.

        left, top, width, height = coords
        conv = 12700.0

        requests = [{
            'createVideo': {
                'objectId': unique_id,
                'source': 'DRIVE',
                'id': video_file_id,
                'elementProperties': {
                    'size': {
                        'width': {'magnitude': float(width / conv), 'unit': 'PT'},
                        'height': {'magnitude': float(height / conv), 'unit': 'PT'}
                    },
                    'transform': {
                        'scaleX': 1.0,
                        'scaleY': 1.0,
                        'translateX': float(left / conv),
                        'translateY': float(top / conv),
                        'unit': 'PT'
                    }
                }
            }
        }]

        presentation = slides_service.presentations().get(presentationId=presentation_id).execute()
        if slide_index >= len(presentation['slides']):
            return False, f"Slide index {slide_index} is out of bounds (Presentation has {len(presentation['slides'])} slides)"

        slide_id = presentation['slides'][slide_index]['objectId']
        requests[0]['createVideo']['elementProperties']['pageObjectId'] = slide_id

        slides_service.presentations().batchUpdate(
            presentationId=presentation_id,
            body={'requests': requests}
        ).execute()
        return True, None
    except Exception as e:
        import traceback
        error_details = traceback.format_exc()
        return False, f"{str(e)}\n{error_details}"
