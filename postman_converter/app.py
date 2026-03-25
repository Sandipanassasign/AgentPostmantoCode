"""
Streamlit Web UI for the Postman to Automation Converter Agent.
Provides drag-and-drop collection upload with real-time pipeline progress.
"""

from __future__ import annotations

import json
import logging
import time
from io import StringIO
from pathlib import Path

import streamlit as st

from postman_converter.config import AgentConfig
from postman_converter.agents.coordinator import CoordinatorAgent, PipelineResult

# ── Page Config ────────────────────────────────────────────────────────

st.set_page_config(
    page_title="Postman → Automation Converter",
    page_icon="🔄",
    layout="wide",
    initial_sidebar_state="expanded",
)

# ── Custom CSS ─────────────────────────────────────────────────────────

st.markdown("""
<style>
    @import url('https://fonts.googleapis.com/css2?family=Inter:wght@400;500;600;700&display=swap');

    .stApp {
        font-family: 'Inter', sans-serif;
    }

    .main-header {
        background: linear-gradient(135deg, #1a1a2e 0%, #16213e 50%, #0f3460 100%);
        padding: 2.5rem;
        border-radius: 16px;
        margin-bottom: 2rem;
        border: 1px solid rgba(255,255,255,0.08);
    }
    .main-header h1 {
        color: #e94560;
        margin: 0 0 0.5rem 0;
        font-size: 2rem;
        font-weight: 700;
    }
    .main-header p {
        color: #a0aec0;
        margin: 0;
        font-size: 1rem;
    }

    .stat-card {
        background: linear-gradient(135deg, #1a1a2e, #16213e);
        border: 1px solid rgba(233,69,96,0.3);
        border-radius: 12px;
        padding: 1.2rem;
        text-align: center;
    }
    .stat-card h3 {
        color: #e94560;
        font-size: 1.8rem;
        margin: 0;
        font-weight: 700;
    }
    .stat-card p {
        color: #a0aec0;
        font-size: 0.85rem;
        margin: 0.3rem 0 0 0;
    }

    .pipeline-step {
        background: rgba(255,255,255,0.03);
        border-left: 3px solid #e94560;
        padding: 0.8rem 1rem;
        margin: 0.4rem 0;
        border-radius: 0 8px 8px 0;
        font-size: 0.9rem;
    }
    .pipeline-step.active {
        border-left-color: #ffd700;
        background: rgba(255,215,0,0.05);
    }
    .pipeline-step.done {
        border-left-color: #00e676;
        background: rgba(0,230,118,0.05);
    }
</style>
""", unsafe_allow_html=True)


# ── Header ─────────────────────────────────────────────────────────────

st.markdown("""
<div class="main-header">
    <h1>🔄 Postman → Automation Converter</h1>
    <p>GD Bank • Multi-Agent Orchestrated Solution • Converts Postman collections into production-ready test code</p>
</div>
""", unsafe_allow_html=True)


# ── Sidebar Configuration ──────────────────────────────────────────────

with st.sidebar:
    st.markdown("## ⚙️ Configuration")

    st.markdown("### 🎯 Target Framework")
    framework = st.selectbox(
        "Framework",
        ["restassured", "playwright", "axios", "requests"],
        format_func=lambda x: {
            "restassured": "🟠 RestAssured (Java)",
            "playwright": "🟢 Playwright (TypeScript)",
            "axios": "🔵 Axios + Jest (JavaScript)",
            "requests": "🐍 Python Requests + pytest",
        }.get(x, x),
        label_visibility="collapsed",
    )

    # Auto-set language based on framework
    framework_lang_map = {
        "restassured": "java",
        "playwright": "typescript",
        "axios": "javascript",
        "requests": "python",
    }
    language = framework_lang_map.get(framework, "java")
    st.info(f"Language: **{language.capitalize()}**")

    st.markdown("---")

    st.markdown("### 📂 Output Mode")
    output_mode = st.radio(
        "How to output generated code:",
        ["standalone", "inject"],
        format_func=lambda x: {
            "standalone": "📦 Standalone Suite (ZIP)",
            "inject": "💉 Inject into Existing Project",
        }.get(x, x),
        label_visibility="collapsed",
    )

    existing_project = None
    if output_mode == "inject":
        existing_project = st.text_input(
            "Existing project path:",
            placeholder="/path/to/your/automation/project",
        )

    st.markdown("---")

    st.markdown("### 🤖 LLM Provider")
    provider = st.selectbox(
        "Provider",
        ["bedrock", "azure_openai"],
        format_func=lambda x: {
            "bedrock": "☁️ Amazon Bedrock",
            "azure_openai": "🔷 Azure OpenAI",
        }.get(x, x),
        label_visibility="collapsed",
    )

    st.markdown("---")

    st.markdown("### 🛡️ Options")
    skip_review = st.checkbox("Skip AI code review (faster)")
    verbose = st.checkbox("Verbose logging")

    output_dir = st.text_input(
        "Output directory:",
        value="./output",
    )


# ── Main Content Area ─────────────────────────────────────────────────

col1, col2 = st.columns([3, 2])

with col1:
    st.markdown("### 📤 Upload Postman Collection")
    uploaded_file = st.file_uploader(
        "Drag & drop or click to upload your Postman collection JSON",
        type=["json"],
        accept_multiple_files=False,
        help="Supports Postman Collection v2.0 and v2.1 formats",
    )

    if uploaded_file:
        try:
            collection_data = json.load(uploaded_file)
            info = collection_data.get("info", {})

            # Preview
            st.success(f"✅ Loaded: **{info.get('name', 'Unknown')}**")

            # Count items
            def count_items(items):
                count = 0
                for item in items:
                    if "item" in item:
                        count += count_items(item["item"])
                    else:
                        count += 1
                return count

            total_items = count_items(collection_data.get("item", []))
            total_folders = sum(
                1 for item in collection_data.get("item", [])
                if "item" in item
            )

            cols = st.columns(3)
            with cols[0]:
                st.markdown(
                    f'<div class="stat-card"><h3>{total_items}</h3>'
                    f'<p>API Requests</p></div>',
                    unsafe_allow_html=True,
                )
            with cols[1]:
                st.markdown(
                    f'<div class="stat-card"><h3>{total_folders}</h3>'
                    f'<p>Folders</p></div>',
                    unsafe_allow_html=True,
                )
            with cols[2]:
                auth_type = collection_data.get("auth", {}).get("type", "none")
                st.markdown(
                    f'<div class="stat-card"><h3>{auth_type}</h3>'
                    f'<p>Auth Type</p></div>',
                    unsafe_allow_html=True,
                )

            # Collection variables preview
            variables = collection_data.get("variable", [])
            if variables:
                with st.expander("📋 Collection Variables", expanded=False):
                    for v in variables:
                        st.code(f"{v.get('key', '')} = {v.get('value', '')}")

        except json.JSONDecodeError:
            st.error("❌ Invalid JSON file. Please upload a valid Postman collection.")

with col2:
    st.markdown("### 🔗 Pipeline")
    steps = [
        ("1️⃣", "Load Collection", "Parsing JSON file"),
        ("2️⃣", "Sanitize", "Scrubbing secrets & PII"),
        ("3️⃣", "Parse", "Building dependency graph"),
        ("4️⃣", "Analyze Framework", "Scanning existing project"),
        ("5️⃣", "Translate", "Generating test code via LLM"),
        ("6️⃣", "Review", "Self-healing code review"),
        ("7️⃣", "Package", "Assembling output"),
    ]

    for icon, name, desc in steps:
        status_class = ""
        if "pipeline_step" in st.session_state:
            step_idx = steps.index((icon, name, desc))
            current_step = st.session_state.get("pipeline_step", -1)
            if step_idx < current_step:
                status_class = "done"
            elif step_idx == current_step:
                status_class = "active"

        st.markdown(
            f'<div class="pipeline-step {status_class}">'
            f'{icon} <strong>{name}</strong> — {desc}</div>',
            unsafe_allow_html=True,
        )


# ── Run Pipeline ───────────────────────────────────────────────────────

st.markdown("---")

run_col1, run_col2, run_col3 = st.columns([1, 2, 1])

with run_col2:
    run_disabled = uploaded_file is None
    run_button = st.button(
        "🚀 Convert Collection",
        use_container_width=True,
        disabled=run_disabled,
        type="primary",
    )

if run_button and uploaded_file:
    st.markdown("---")
    st.markdown("### ⏳ Pipeline Execution")

    # Setup logging capture
    log_capture = StringIO()
    handler = logging.StreamHandler(log_capture)
    handler.setLevel(logging.INFO if not verbose else logging.DEBUG)
    handler.setFormatter(
        logging.Formatter("%(asctime)s │ %(levelname)-8s │ %(message)s", "%H:%M:%S")
    )
    root_logger = logging.getLogger("postman_converter")
    root_logger.addHandler(handler)
    root_logger.setLevel(logging.DEBUG)

    progress_bar = st.progress(0, text="Initializing pipeline…")
    status_text = st.empty()
    log_container = st.expander("📜 Pipeline Logs", expanded=True)

    try:
        # Reset file position
        uploaded_file.seek(0)
        collection_data = json.load(uploaded_file)

        # Initialize config
        config = AgentConfig.from_env()
        config.llm_provider = provider

        coordinator = CoordinatorAgent(config=config)

        # Progress simulation with real pipeline
        steps_desc = [
            (0.05, "Loading Postman collection…"),
            (0.15, "Sanitizing sensitive data…"),
            (0.30, "Parsing collection & building dependency graph…"),
            (0.45, "Analyzing existing framework…" if existing_project else "Skipping framework analysis…"),
            (0.65, f"Generating {framework} ({language}) code via LLM…"),
            (0.85, "Reviewing generated code…" if not skip_review else "Skipping review…"),
            (0.95, "Packaging output…"),
        ]

        # Run the actual pipeline
        for i, (pct, desc) in enumerate(steps_desc):
            progress_bar.progress(pct, text=desc)
            status_text.info(f"⏳ {desc}")
            st.session_state["pipeline_step"] = i
            time.sleep(0.3)  # Brief visual pause

        result = coordinator.run(
            postman_json=collection_data,
            target_framework=framework,
            target_language=language,
            existing_project_path=existing_project if output_mode == "inject" else None,
            output_dir=output_dir,
            skip_review=skip_review,
        )

        progress_bar.progress(1.0, text="Complete!")
        st.session_state["pipeline_step"] = len(steps_desc)

        # Show results
        if result.success:
            st.balloons()
            st.success("✅ **Conversion Complete!**")

            # Stats row
            res_cols = st.columns(4)
            with res_cols[0]:
                st.metric("Files Generated", result.total_files_generated)
            with res_cols[1]:
                st.metric("Requests Converted", result.total_requests)
            with res_cols[2]:
                st.metric("Secrets Redacted", result.sanitizer_findings)
            with res_cols[3]:
                st.metric("Time (seconds)", f"{result.execution_time_seconds:.1f}")

            # Generated code display
            if result.suite:
                st.markdown("### 📄 Generated Code")

                tabs = st.tabs(
                    [f"📝 {f.file_path}" for f in result.suite.files]
                    + [f"🔐 {f.file_path}" for f in result.suite.auth_utilities]
                    + [f"⚙️ {f.file_path}" for f in result.suite.config_files]
                )

                all_files = (
                    result.suite.files
                    + result.suite.auth_utilities
                    + result.suite.config_files
                )

                for tab, gen_file in zip(tabs, all_files):
                    with tab:
                        st.code(gen_file.content, language=gen_file.language)

            # Download button
            if output_mode == "standalone" and result.output_path:
                output_path = Path(result.output_path)
                if output_path.exists() and output_path.suffix == ".zip":
                    with open(output_path, "rb") as f:
                        st.download_button(
                            label="📥 Download Generated Suite (.zip)",
                            data=f.read(),
                            file_name="generated_suite.zip",
                            mime="application/zip",
                            use_container_width=True,
                        )
            elif output_mode == "inject":
                st.info(f"📂 Files injected into: `{result.output_path}`")

        else:
            st.error("❌ **Pipeline Failed**")
            for err in result.errors:
                st.error(f"Error: {err}")

    except Exception as e:
        st.error(f"❌ Pipeline error: {str(e)}")

    finally:
        # Show captured logs
        with log_container:
            log_output = log_capture.getvalue()
            if log_output:
                st.code(log_output, language="log")
            else:
                st.info("No log output captured.")

        root_logger.removeHandler(handler)


# ── Footer ─────────────────────────────────────────────────────────────

st.markdown("---")
st.markdown(
    '<p style="text-align: center; color: #666; font-size: 0.8rem;">'
    "Postman → Automation Converter Agent v1.0 • GD Bank • "
    "Multi-Agent Orchestrated Solution"
    "</p>",
    unsafe_allow_html=True,
)
