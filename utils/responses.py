"""Uniform response shape across every route, every role."""

from flask import jsonify


def success(message: str = "Success", data=None, status: int = 200):
    body = {"success": True, "message": message}
    if data is not None:
        body["data"] = data
    return jsonify(body), status


def error(message: str = "Something went wrong", status: int = 400, errors=None):
    body = {"success": False, "message": message}
    if errors is not None:
        body["errors"] = errors
    return jsonify(body), status
