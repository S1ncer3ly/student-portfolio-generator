import json
import os
import streamlit as st

THEME_CONFIG_FILE = "themes_config.json"

def load_themes():
    """Load theme mappings from the JSON file."""
    if not os.path.exists(THEME_CONFIG_FILE):
        # Default mappings if file doesn't exist
        default_themes = {
            "Grade 1": "Default_Theme_1",
            "Grade 2": "Default_Theme_2",
            "Grade 3": "Default_Theme_3",
        }
        save_themes(default_themes)
        return default_themes

    try:
        with open(THEME_CONFIG_FILE, "r") as f:
            return json.load(f)
    except Exception as e:
        st.error(f"Error loading theme config: {e}")
        return {}

def save_themes(themes):
    """Save theme mappings to the JSON file."""
    try:
        with open(THEME_CONFIG_FILE, "w") as f:
            json.dump(themes, f, indent=4)
        return True
    except Exception as e:
        st.error(f"Error saving theme config: {e}")
        return False

def get_theme_for_class(class_name):
    """Get the theme associated with a specific class.
    Handles case-insensitive matching and common digit/letter substitutions.
    """
    themes = load_themes()

    # Normalize the input class name
    normalized_input = str(class_name).strip().upper()

    # 1. Try exact match (normalized)
    # We normalize the keys in the config for the search
    normalized_themes = {str(k).strip().upper(): v for k, v in themes.items()}

    if normalized_input in normalized_themes:
        return normalized_themes[normalized_input]

    # 2. Common substitutions (B <-> 8, etc.)
    # If the user typed 'B' but the config has '8' (or vice versa)
    substitutions = {
        "B": "8",
        "8": "B",
        "O": "0",
        "0": "O"
    }

    if normalized_input in substitutions:
        alt_class = substitutions[normalized_input]
        if alt_class in normalized_themes:
            return normalized_themes[alt_class]

    return "Default_Theme"
