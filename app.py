import os
import json
import tempfile
import streamlit as st
from pathlib import Path

from postman_converter.config import AgentConfig
from postman_converter.agents.coordinator import CoordinatorAgent

st.set_page_config(
    page_title="Postman to Automation Converter",
    page_icon="🚀",
    layout="wide"
)

st.title("Postman to Automation Converter 🚀")
st.markdown("Convert Postman collections into executable automation test suites powered by AI.")

# Initialize session state for results
if "result_zip_path" not in st.session_state:
    st.session_state.result_zip_path = None
if "result_logs" not in st.session_state:
    st.session_state.result_logs = []

st.sidebar.header("Pipeline Configuration")

framework_options = {
    "RestAssured": "restassured",
    "Playwright": "playwright",
    "Axios": "axios",
    "Python Requests": "requests"
}

language_options = {
    "Java": "java",
    "TypeScript": "typescript",
    "JavaScript": "javascript",
    "Python": "python"
}

selected_framework_label = st.sidebar.selectbox("Target Framework", list(framework_options.keys()))
selected_lang_label = st.sidebar.selectbox("Target Language", list(language_options.keys()))

target_framework = framework_options[selected_framework_label]
target_language = language_options[selected_lang_label]

st.sidebar.markdown("---")
skip_review = st.sidebar.checkbox("Skip AI Review Step (Faster)", value=False)
existing_project = st.sidebar.text_input("Inject to Existing Project (Optional path)", value="")

uploaded_file = st.file_uploader("Upload Postman Collection (JSON)", type=["json"])

def run_pipeline(postman_json_data, output_dir):
    try:
        config = AgentConfig.from_env()
    except Exception as e:
        st.error(f"Configuration Error: {e}\nPlease check your .env file.")
        return None

    coordinator = CoordinatorAgent(config=config)
    
    with st.status("Running Conversion Pipeline...", expanded=True) as status:
        st.write("Step 1/6: Loading Postman collection…")
        st.write("Step 2/6: Sanitizing sensitive data…")
        st.write("Step 3/6: Parsing collection…")
        st.write("Step 4/6: Analyzing existing framework (if applicable)…")
        st.write(f"Step 5/6: Generating {target_framework} ({target_language}) code…")
        if not skip_review:
            st.write("Step 6/6: Reviewing generated code…")
            
        result = coordinator.run(
            postman_json=postman_json_data,
            target_framework=target_framework,
            target_language=target_language,
            existing_project_path=existing_project if existing_project else None,
            output_dir=output_dir,
            skip_review=skip_review
        )
        
        if result.success:
            status.update(label="Conversion Complete!", state="complete", expanded=False)
        else:
            status.update(label="Conversion Failed!", state="error", expanded=True)
            for err in result.errors:
                st.error(err)
                
    return result


if uploaded_file is not None:
    # Try to parse JSON to ensure it's valid
    try:
        collection_data = json.load(uploaded_file)
        st.success(f"Loaded collection: {collection_data.get('info', {}).get('name', 'Unknown')}")
    except Exception as e:
        st.error(f"Invalid JSON file: {e}")
        st.stop()
        
    if st.button("Convert Collection", type="primary"):
        # Create a temp directory for output
        temp_dir = tempfile.mkdtemp()
        
        result = run_pipeline(collection_data, temp_dir)
        
        if result and result.success:
            st.session_state.result_zip_path = result.output_path
            
            st.subheader("🎉 Generation Summary")
            col1, col2, col3, col4 = st.columns(4)
            col1.metric("Requests Converted", result.total_requests)
            col2.metric("Files Generated", result.total_files_generated)
            col3.metric("Secrets Redacted", result.sanitizer_findings)
            col4.metric("Time Taken (s)", f"{result.execution_time_seconds:.1f}")
            
            if result.suite:
                st.subheader("Generated Files Preview")
                for file in result.suite.files:
                    with st.expander(f"📄 {file.file_path}"):
                        st.code(file.content, language=file.language)
                        
                for cfile in result.suite.config_files:
                    with st.expander(f"⚙️ {cfile.file_path}"):
                        st.code(cfile.content, language=cfile.language)
                        
                for auth_file in result.suite.auth_utilities:
                    with st.expander(f"🔐 {auth_file.file_path}"):
                        st.code(auth_file.content, language=auth_file.language)

if st.session_state.result_zip_path and os.path.exists(st.session_state.result_zip_path):
    st.markdown("---")
    st.subheader("Download Artifacts")
    
    zip_path = st.session_state.result_zip_path
    if zip_path.endswith('.zip'):
        with open(zip_path, "rb") as fp:
            st.download_button(
                label="⬇️ Download Generated Test Suite (.zip)",
                data=fp,
                file_name=os.path.basename(zip_path),
                mime="application/zip",
                type="primary"
            )
    else:
        st.success(f"Files successfully injected into existing project at: `{zip_path}`")
