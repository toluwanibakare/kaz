"""Filesystem tools — safe, confirm on delete."""
from __future__ import annotations
from pathlib import Path
from pydantic import BaseModel
import os, subprocess, shutil, sys

class ListFilesArgs(BaseModel):
    path: str = "~/Downloads"

class SearchFilesArgs(BaseModel):
    query: str
    directory: str = "~/Downloads"

class OpenFileArgs(BaseModel):
    path: str

class CreateFileArgs(BaseModel):
    path: str
    content: str

class DeleteFileArgs(BaseModel):
    path: str

async def list_files(args: ListFilesArgs):
    p = Path(args.path).expanduser()
    if not p.exists():
        return False, f"Path not found: {p}"
    files = list(p.iterdir())[:50]
    return True, "\n".join(str(f) for f in files) or "(empty)"

async def search_files(args: SearchFilesArgs):
    p = Path(args.directory).expanduser()
    if not p.exists():
        return False, f"Directory not found: {p}"
    matches = []
    for file in p.rglob("*"):
        if args.query.lower() in file.name.lower():
            matches.append(str(file))
        if len(matches) >= 20:
            break
    return True, "\n".join(matches) or f"No files matching '{args.query}'"

async def open_file(args: OpenFileArgs):
    p = Path(args.path).expanduser()
    if not p.exists():
        return False, f"File not found: {p}"
    if sys.platform == "win32":
        os.startfile(str(p))  # the file's default app, like xdg-open
    else:
        subprocess.Popen(["xdg-open", str(p)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    return True, f"Opened {p}"

async def create_file(args: CreateFileArgs):
    p = Path(args.path).expanduser()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(args.content)
    return True, f"Created {p}"

async def delete_file(args: DeleteFileArgs):
    # caller must have confirmation
    p = Path(args.path).expanduser()
    if not p.exists():
        return False, f"Not found: {p}"
    p.unlink()
    return True, f"Deleted {p}"
