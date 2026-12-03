import os
import streamlit as st
from dotenv import load_dotenv
from ingest import ingest_dataset
from agent import InvestigativeAgent
from tests.regression_suite import REGRESSION_PROMPTS

load_dotenv()

st.set_page_config(page_title="CyberQuest Multi-Source Investigator", layout="wide")
st.title("Multi-Source Forensic & Enterprise RAG Investigator")

with st.sidebar:
    st.header("1. Dataset Configuration")
    dataset_dir = st.text_input("Dataset Directory Path", value="./mwi_dataset-main")
    index_dir = st.text_input("Index Storage Path", value="./rag_storage")

    if st.button("Build / Rebuild Multi-Source Index", type="primary"):
        with st.spinner("Indexing SQLite, CSVs, TSVs, Excel, PDFs, DOCX, Emails, Slack & Logs..."):
            try:
                stats = ingest_dataset(dataset_dir, index_dir)
                st.success(
                    f"Indexed {stats['tables_indexed']} SQL tables, "
                    f"{stats['chunks_indexed']} hybrid chunks, and "
                    f"{stats['raw_log_files']} raw log files "
                    f"({stats['total_files']} total files)."
                )
                if stats.get("unsupported_files"):
                    st.warning(f"Unsupported files skipped: {', '.join(stats['unsupported_files'])}")
                if stats.get("failed_files"):
                    st.error(f"Failed files: {', '.join(stats['failed_files'])}")
            except Exception as exc:
                st.error(f"Ingestion failed: {exc}")

    st.header("2. LLM Configuration")
    provider = st.selectbox(
        "Provider",
        ["Google Gemini (OpenAI Endpoint)", "OpenAI", "Groq", "OpenRouter"],
    )
    default_url = {
        "Google Gemini (OpenAI Endpoint)": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "OpenAI": "https://api.openai.com/v1",
        "Groq": "https://api.groq.com/openai/v1",
        "OpenRouter": "https://openrouter.ai/api/v1",
    }[provider]
    default_model = {
        "Google Gemini (OpenAI Endpoint)": "gemini-2.5-pro",
        "OpenAI": "gpt-4o",
        "Groq": "llama-3.3-70b-versatile",
        "OpenRouter": "google/gemini-2.5-pro",
    }[provider]

    base_url = st.text_input("Base URL", value=default_url)
    model_name = st.text_input("Model Name", value=default_model)
    default_key = (
        os.getenv("LLM_API_KEY")
        or os.getenv("GEMINI_API_KEY")
        or os.getenv("OPENAI_API_KEY")
        or os.getenv("GROQ_API_KEY")
        or ""
    )
    api_key = st.text_input("API Key", type="password", value=default_key)
    max_hops = st.slider("Max Investigative Hops", min_value=4, max_value=20, value=14)

with st.expander("Regression Test Suite Presets (Tests 1–6)"):
    preset_name = st.selectbox("Select a regression test prompt", ["(Custom Question)"] + list(REGRESSION_PROMPTS.keys()))
    if preset_name != "(Custom Question)" and st.button("Load Selected Test Prompt"):
        st.session_state["query_input"] = REGRESSION_PROMPTS[preset_name]

query = st.text_area(
    "Enter Investigation Question:",
    key="query_input",
    height=110,
    placeholder="Paste the audit, compliance, or incident root-cause question here...",
)

if st.button("Run Multi-Hop Investigation", type="primary") and query.strip():
    if not api_key:
        st.error("Enter an API key in the sidebar (or set LLM_API_KEY in .env).")
    else:
        try:
            with st.spinner("Running multi-hop cross-source investigation..."):
                agent = InvestigativeAgent(dataset_dir, index_dir, api_key, base_url, model_name)
                answer, trace = agent.run(query, max_hops=max_hops)
                st.session_state["last_answer"] = answer
                st.session_state["last_trace"] = trace
                st.session_state["last_warnings"] = agent.last_audit_warnings
        except Exception as exc:
            st.error(f"Investigation failed: {exc}")

if "last_answer" in st.session_state:
    answer = st.session_state["last_answer"]
    trace = st.session_state.get("last_trace", [])
    warnings = st.session_state.get("last_warnings", [])

    if warnings:
        st.warning("Citation Audit Warnings (verify manually before submitting):\n- " + "\n- ".join(warnings))

    st.markdown(answer)

    st.download_button(
        "Download Report (.md)",
        data=answer,
        file_name="investigation_report.md",
        mime="text/markdown",
    )

    with st.expander("Copy Raw Markdown Report"):
        st.code(answer, language="markdown")

    with st.expander(f"View Investigative Tool Trace ({len(trace)} tool calls)"):
        for item in trace:
            st.markdown(f"**Hop {item['hop']} — `{item['tool']}`**")
            st.json(item["args"])
            st.text(item["output"])
