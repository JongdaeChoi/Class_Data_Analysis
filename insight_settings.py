import os
import sqlite3

import streamlit as st

from insight_history import get_ai_preferences, save_ai_preferences
from openai_reasoning import EFFORT_LEVELS, default_effort
from openai_reports import DEFAULT_OPENAI_MODEL, OPENAI_MODELS
from report_providers import OLLAMA_MODEL
from sites_settings_sync import sync_shared_settings
from windows_credentials import delete_api_key, read_api_key, write_api_key

PROVIDERS = ("Ollama (로컬)", "OpenAI API")
KEY_INPUT = "insights_openai_key_input"
KEY_OPT_IN = "insights_remember_openai_key"
KEY_RESET = "insights_clear_key_input"


def normalize_preferences(preferences):
    provider = preferences.get("provider")
    model = preferences.get("model")
    effort = preferences.get("effort")
    if provider not in PROVIDERS:
        provider = PROVIDERS[0]
    if model not in OPENAI_MODELS:
        model = DEFAULT_OPENAI_MODEL
    if effort not in EFFORT_LEVELS[model]:
        effort = default_effort(model)
    return provider, model, effort


def selected_ai_settings():
    state = st.session_state
    defaults = state.get("insights_ai_defaults")
    if defaults is None:
        defaults = normalize_preferences(get_ai_preferences())
    provider = state.get("insights_ai_provider", defaults[0])
    if provider != "OpenAI API":
        return provider, OLLAMA_MODEL, None, ""

    model = state.get("insights_openai_model", state.get("insights_ai_model_draft", defaults[1]))
    efforts = state.get("insights_ai_effort_drafts", {defaults[1]: defaults[2]})
    effort = state.get(f"openai_reasoning_{model}", efforts.get(model, default_effort(model)))
    provider, model, effort = normalize_preferences({"provider": provider, "model": model, "effort": effort})
    key = os.environ.get("OPENAI_API_KEY", "").strip() or state.get(KEY_INPUT, "").strip()
    if not key:
        try:
            key = read_api_key()
        except (OSError, UnicodeError) as error:
            raise ValueError("Windows에 저장된 API 키를 읽을 수 없습니다.") from error
    return provider, model, effort, key


def reset_key_input(message):
    st.session_state[KEY_RESET] = True
    st.session_state.insights_notice = message
    st.rerun()


def notify_sites_sync(provider, model, effort, api_key):
    if provider != "OpenAI API":
        return
    result = sync_shared_settings(model, effort, api_key)
    if result.startswith("Sites 동기화 실패"):
        st.warning(result)
    elif result:
        st.toast(result)


def ai_settings_controls():
    state = st.session_state
    if "insights_ai_defaults" not in state:
        try:
            state.insights_ai_defaults = normalize_preferences(get_ai_preferences())
        except sqlite3.Error:
            st.error("저장된 AI 설정을 불러올 수 없습니다.")
            state.insights_ai_defaults = normalize_preferences({})
    saved_provider, saved_model, saved_effort = state.insights_ai_defaults
    if state.pop(KEY_RESET, False):
        state[KEY_INPUT] = ""
        state[KEY_OPT_IN] = False

    provider = st.radio("보고서 생성 방식", PROVIDERS, index=PROVIDERS.index(saved_provider),
                        key="insights_ai_provider", horizontal=True, label_visibility="collapsed")
    model = state.get("insights_ai_model_draft", saved_model)
    effort_by_model = state.get("insights_ai_effort_drafts", {saved_model: saved_effort})
    draft_key = environment_key = stored_key = ""
    remember_key = False
    if provider == "OpenAI API":
        model_cell, effort_cell = st.columns([2, 1])
        model = model_cell.selectbox("OpenAI 모델", OPENAI_MODELS, key="insights_openai_model",
                                     index=OPENAI_MODELS.index(model))
        state.insights_ai_model_draft = model
        levels = EFFORT_LEVELS[model]
        effort = effort_cell.selectbox(
            "추론 수준", levels, index=levels.index(effort_by_model.get(model, default_effort(model))),
            key=f"openai_reasoning_{model}",
        )
        state.insights_ai_effort_drafts = {**effort_by_model, model: effort}

        environment_key = os.environ.get("OPENAI_API_KEY", "").strip()
        try:
            stored_key = read_api_key()
        except (OSError, UnicodeError):
            st.warning("Windows에 저장된 API 키를 읽을 수 없습니다.")
        if environment_key:
            st.caption("환경 변수 OPENAI_API_KEY를 사용합니다.")
        else:
            draft_key = st.text_input(
                "OpenAI API 키", type="password", key=KEY_INPUT,
                placeholder="••••••••••••" if stored_key else "",
            ).strip()
            if stored_key and not draft_key:
                st.caption("저장된 키 사용 중")
            remember_key = st.checkbox("이 PC에 API 키 저장", key=KEY_OPT_IN)
    else:
        effort = effort_by_model.get(model, default_effort(model))

    with st.container(horizontal=True):
        save = st.button("설정 저장")
        delete = st.button("저장된 키 삭제") if stored_key else False
    if delete:
        try:
            delete_api_key()
        except OSError:
            st.error("저장된 API 키를 삭제할 수 없습니다.")
        else:
            reset_key_input("저장된 API 키를 삭제했습니다.")
    if save:
        if remember_key and not draft_key and not stored_key:
            st.warning("저장할 API 키를 입력해 주세요.")
        else:
            try:
                save_ai_preferences(provider, model, effort)
            except sqlite3.Error:
                st.error("AI 설정을 저장할 수 없습니다.")
            else:
                if remember_key and draft_key:
                    try:
                        write_api_key(draft_key)
                    except (OSError, ValueError):
                        st.error("AI 설정은 저장했습니다. API 키를 저장할 수 없습니다. 키 형식과 Windows 자격 증명 관리자를 확인해 주세요.")
                    else:
                        notify_sites_sync(provider, model, effort, environment_key or draft_key)
                        reset_key_input("AI 설정과 API 키를 저장했습니다.")
                else:
                    st.toast("AI 설정을 저장했습니다.")
                    notify_sites_sync(provider, model, effort, environment_key or draft_key or stored_key)

    api_key = environment_key or draft_key or stored_key
    return provider, model if provider == "OpenAI API" else OLLAMA_MODEL, effort, api_key
