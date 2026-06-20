from __future__ import annotations

import csv
from pathlib import Path
from typing import BinaryIO, Iterable

from openpyxl import load_workbook


def normalize_username(raw_name: object) -> str:
    username = str(raw_name or "").strip()
    if not username:
        return ""
    return username if username.startswith("@") else f"@{username}"


def normalize_usernames(raw_names: Iterable[object]) -> list[str]:
    usernames: list[str] = []
    seen: set[str] = set()
    for raw_name in raw_names:
        username = normalize_username(raw_name)
        if username and username not in seen:
            usernames.append(username)
            seen.add(username)
    return usernames


def import_usernames(filename: str, file_obj: BinaryIO) -> list[str]:
    suffix = Path(filename).suffix.lower()
    if suffix == ".txt":
        return import_txt(file_obj)
    if suffix == ".xlsx":
        return import_xlsx(file_obj)
    if suffix == ".csv":
        return import_csv(file_obj)
    raise ValueError("仅支持 .csv、.txt、.xlsx 文件")


def import_txt(file_obj: BinaryIO) -> list[str]:
    text = file_obj.read().decode("utf-8-sig")
    return normalize_usernames(text.splitlines())


def import_csv(file_obj: BinaryIO) -> list[str]:
    text = file_obj.read().decode("utf-8-sig")
    rows = list(csv.reader(text.splitlines()))
    if not rows:
        return []

    headers = [cell.strip().lower() for cell in rows[0]]
    if "username" in headers:
        index = headers.index("username")
        values = [row[index] for row in rows[1:] if len(row) > index]
    else:
        values = [row[0] for row in rows if row]
    return normalize_usernames(values)


def import_xlsx(file_obj: BinaryIO) -> list[str]:
    workbook = load_workbook(file_obj, read_only=True, data_only=True)
    sheet = workbook.active
    rows = list(sheet.iter_rows(values_only=True))
    if not rows:
        return []

    headers = [str(cell or "").strip().lower() for cell in rows[0]]
    if "username" in headers:
        index = headers.index("username")
        values = [row[index] for row in rows[1:] if len(row) > index]
    else:
        values = [row[0] for row in rows if row]
    return normalize_usernames(values)


def save_usernames_csv(usernames: list[str], path: str | Path = "users.csv") -> Path:
    output_path = Path(path)
    with output_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["username"])
        for username in usernames:
            writer.writerow([username])
    return output_path
