"""Sync owner model settings from the Windows app to the private Sites Worker."""
import ctypes
import hashlib
import hmac
import json
import time
from urllib.error import HTTPError, URLError
from urllib.request import Request, build_opener, HTTPRedirectHandler

from windows_credentials import CredentialPointer, GENERIC, NOT_FOUND, credential_api

SITE_ORIGIN = "https://class-data-analysis.rainygerbil5.chatgpt.site"
SERVICE_TARGET = "Class_Data_Analysis/Sites-private-access"


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, request, file_pointer, code, message, headers, new_url):
        return None


def read_service_access():
    api = credential_api()
    pointer = CredentialPointer()
    if not api.CredReadW(SERVICE_TARGET, GENERIC, 0, ctypes.byref(pointer)):
        error = ctypes.get_last_error()
        if error == NOT_FOUND:
            return ""
        raise ctypes.WinError(error)
    try:
        entry = pointer.contents
        return ctypes.string_at(entry.CredentialBlob, entry.CredentialBlobSize).decode("ascii")
    finally:
        api.CredFree(pointer)


def sync_shared_settings(model, effort, openai_key):
    try:
        service_access = read_service_access()
        if not service_access:
            return ""
        if not openai_key:
            return "Sites 동기화 실패. 연결된 공용 OpenAI 키를 확인해 주세요."
        timestamp = str(time.time_ns() // 1_000_000)
        payload = json.dumps({"model": model, "effort": effort}, ensure_ascii=True).encode("ascii")
        message = ("class-data-analysis-sites:" + timestamp + "\n").encode("ascii") + payload
        signature = hmac.new(openai_key.encode("ascii"), message, hashlib.sha256).hexdigest()
        request = Request(SITE_ORIGIN + "/api/owner/settings", data=payload, method="PUT", headers={
            "Content-Type": "application/json",
            "OAI-Sites-Authorization": "Bearer " + service_access,
            "X-Config-Time": timestamp,
            "X-Config-Signature": signature,
        })
        with build_opener(NoRedirect).open(request, timeout=3) as response:
            update = json.load(response)
        if update.get("model") != model or update.get("effort") != effort:
            return "Sites 동기화 실패. 서버 설정을 확인해 주세요."
        return "Sites 공용 설정 동기화 완료."
    except HTTPError as error:
        return "Sites 동기화 실패. 서버 응답 " + str(error.code) + "."
    except (OSError, URLError, ValueError):
        return "Sites 동기화 실패. 연결을 확인해 주세요."
