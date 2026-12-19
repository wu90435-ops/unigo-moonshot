"""LINE Login test entry point for the UNIGO member portal."""

import json
import os
from secrets import compare_digest, token_urlsafe
from urllib.parse import urlencode
from urllib.request import Request, urlopen

from flask import Blueprint, Response, redirect, request

line_login = Blueprint("line_login", __name__)
CALLBACK = "https://unigo-moonshot.vercel.app/member/line/callback"
FLOW_COOKIE = "__Host-unigo-line-flow"


def call_line(path, values):
    http_request = Request(
        "https://api.line.me" + path,
        data=urlencode(values).encode("ascii"),
        headers={"Content-Type": "application/x-www-form-urlencoded"},
    )
    with urlopen(http_request, timeout=8) as response:
        return json.load(response)


def message(text, status=200):
    return Response(
        '<!doctype html><html lang="zh-Hant"><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>UNIGO 會員 LINE 登入</title><link rel="stylesheet" href="/style.css">'
        '<main><h1>UNIGO X MOONSHOT</h1><p>' + text + '</p>'
        '<p><a href="/member/line">返回 LINE 登入</a></p></main></html>',
        status=status, mimetype="text/html",
        headers={"Referrer-Policy": "no-referrer"},
    )


@line_login.get("/member/line")
def member_line():
    return message('會員登入測試。<a href="/member/line/start">使用 LINE 登入</a>')


@line_login.get("/member/line/start")
def start():
    channel = os.environ.get("LINE_CHANNEL_ID", "")
    if not channel.isdecimal() or not os.environ.get("LINE_CHANNEL_SECRET"):
        return message("LINE 登入尚未完成設定。", 503)
    state, nonce = token_urlsafe(32), token_urlsafe(32)
    url = "https://access.line.me/oauth2/v2.1/authorize?" + urlencode({
        "response_type": "code", "client_id": channel, "redirect_uri": CALLBACK,
        "state": state, "nonce": nonce, "scope": "openid profile",
    })
    response = redirect(url)
    response.set_cookie(FLOW_COOKIE, f"{state}.{nonce}", max_age=600,
                        secure=True, httponly=True, samesite="Lax", path="/")
    response.headers["Referrer-Policy"] = "no-referrer"
    return response


@line_login.get("/member/line/callback")
def callback():
    state, _, nonce = request.cookies.get(FLOW_COOKIE, "").partition(".")
    returned_state = request.args.get("state", "")
    code = request.args.get("code", "")
    channel = os.environ.get("LINE_CHANNEL_ID", "")
    secret = os.environ.get("LINE_CHANNEL_SECRET")
    if (not state or not nonce or not returned_state.isascii()
            or not compare_digest(state, returned_state)):
        response = message("登入連線已過期，請重新開始。", 400)
    elif request.args.get("error") or not code:
        response = message("LINE 登入未完成，可以返回重試。", 400)
    elif not channel.isdecimal() or not secret:
        response = message("LINE 登入尚未完成設定。", 503)
    else:
        try:
            authorization = call_line("/oauth2/v2.1/token", {
                "grant_type": "authorization_code", "code": code,
                "redirect_uri": CALLBACK, "client_id": channel, "client_secret": secret,
            })
            claims = call_line("/oauth2/v2.1/verify", {
                "id_token": authorization["id_token"], "client_id": channel, "nonce": nonce,
            })
            if claims.get("aud") != channel or claims.get("nonce") != nonce or not claims.get("sub"):
                raise ValueError("LINE identity verification failed")
            response = message("LINE 登入驗證成功。會員帳戶綁定尚未開放。")
        except (OSError, TimeoutError, ValueError, KeyError, TypeError):
            response = message("暫時無法驗證 LINE 登入，請重新開始。", 502)
    response.delete_cookie(FLOW_COOKIE, secure=True, httponly=True, samesite="Lax", path="/")
    return response
