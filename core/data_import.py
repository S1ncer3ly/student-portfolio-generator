import pandas as pd
import streamlit as st


def load_student_data(uploaded_data):
    try:
        if uploaded_data.name.endswith(".csv"):
            dataframe = pd.read_csv(uploaded_data)
        else:
            dataframe = pd.read_excel(uploaded_data)
    except Exception as error:
        st.error(f"An error occurred: {error}")
        return None

    if dataframe.empty:
        st.error("The uploaded file is empty.")
        return None
    return dataframe


def render_data_import():
    st.subheader("Step 1: Import Student List")

    import_method = st.radio("Import Method", ["Upload File", "Manual Entry"], index=0, horizontal=True)

    dataframe = None
    mapping = {}
    uploaded_data = None

    if import_method == "Upload File":
        uploaded_data = st.file_uploader("Upload Student CSV or Excel", type=["csv", "xlsx"])
        if uploaded_data:
            dataframe = load_student_data(uploaded_data)
            if dataframe is not None:
                st.write("### Preview of Student Data")
                st.dataframe(dataframe, use_container_width=True)
                st.divider()
                st.write("### Column Mapping")
                first_column, second_column = st.columns(2)
                with first_column:
                    mapping["name"] = st.selectbox("Which column is the Student Name?", options=dataframe.columns)
                    mapping["class"] = st.selectbox("Which column is the Class?", options=dataframe.columns)
                with second_column:
                    mapping["section"] = st.selectbox("Which column is the Section?", options=dataframe.columns)
                    mapping["theme"] = st.selectbox(
                        "Which column is the Theme? (Optional)",
                        options=[None] + list(dataframe.columns),
                    )
    else:
        st.write("### Manual Data Entry")
        st.info("Enter student details below. You can add rows by clicking the '+' at the bottom of the table.")

        # Initial template for manual entry
        default_data = pd.DataFrame([
            {"Name": "", "Class": "", "Section": ""}
        ])

        # Use st.data_editor for a spreadsheet-like experience
        edited_df = st.data_editor(
            default_data,
            num_rows="dynamic",
            use_container_width=True,
            key="manual_entry_editor"
        )

        # Clean up empty rows and set dataframe
        dataframe = edited_df[edited_df["Name"].str.strip() != ""].copy()

        if not dataframe.empty:
            # For manual entry, mapping is fixed to our column names
            mapping = {
                "name": "Name",
                "class": "Class",
                "section": "Section",
                "theme": None # Explicitly set to None so automatic lookup is triggered
            }
            st.write("### Data Preview")
            st.dataframe(dataframe, use_container_width=True)

    return uploaded_data, dataframe, mapping
