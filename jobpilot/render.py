"""Render the tailored CV and cover letter to .docx (ATS-friendly) and convert to PDF when possible."""
from __future__ import annotations

import contextlib
import io
import json
import re
import shutil
import subprocess
import sys
from datetime import datetime
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Inches, Pt
from loguru import logger

from .cv_parser import MasterCV
from .models import CoverLetter, Job, TailoredCV

FONT = "Calibri"


def folder_name(job: Job, when: datetime) -> str:
    def s(t: str, n: int) -> str:
        return re.sub(r"[^A-Za-z0-9]+", "-", t).strip("-")[:n] or "x"
    return f"{s(job.company, 40)}_{s(job.title, 50)}_{when:%Y-%m-%d}"


def _new_doc() -> Document:
    doc = Document()
    for section in doc.sections:
        section.top_margin = section.bottom_margin = Inches(0.7)
        section.left_margin = section.right_margin = Inches(0.8)
    style = doc.styles["Normal"]
    style.font.name = FONT
    style.font.size = Pt(11)
    style.paragraph_format.space_after = Pt(2)
    for name in ("Heading 1", "Heading 2"):
        h = doc.styles[name]
        h.font.name = FONT
        h.font.size = Pt(18 if name == "Heading 1" else 12.5)
        h.font.bold = True
        h.paragraph_format.space_before = Pt(10 if name == "Heading 2" else 0)
        h.paragraph_format.space_after = Pt(3)
    return doc


def _contact_line(cv: MasterCV) -> str:
    keys = ["email", "phone", "location", "linkedin", "portfolio", "github", "website"]
    return " | ".join(cv.contact[k] for k in keys if cv.contact.get(k))


def _header(doc: Document, cv: MasterCV) -> None:
    doc.add_heading(cv.name or "Your Name", level=1)
    doc.add_paragraph(_contact_line(cv))


def _bullet(doc: Document, text: str) -> None:
    p = doc.add_paragraph(text, style="List Bullet")
    p.paragraph_format.space_after = Pt(1)


def _entry_line(doc: Document, bold: str, rest: str) -> None:
    p = doc.add_paragraph()
    p.paragraph_format.space_before = Pt(4)
    p.add_run(bold).bold = True
    if rest:
        p.add_run(f" | {rest}")


def render_cv(cv: MasterCV, t: TailoredCV, path: Path) -> Path:
    doc = _new_doc()
    _header(doc, cv)
    doc.add_heading("Summary", level=2)
    doc.add_paragraph(t.summary)
    doc.add_heading("Skills", level=2)
    doc.add_paragraph(", ".join(t.skills))
    if t.experience:
        doc.add_heading("Experience", level=2)
        for e in t.experience:
            _entry_line(doc, f"{e.title}, {e.company}", " | ".join(filter(None, [e.dates, e.location])))
            for b in e.bullets:
                _bullet(doc, b)
    if t.projects:
        doc.add_heading("Projects", level=2)
        master = {p.get(0).lower(): p for p in cv.projects}
        for p in t.projects:
            m = master.get(p.name.lower())
            _entry_line(doc, p.name, " | ".join(filter(None, m.fields[1:])) if m else "")
            for b in p.bullets:
                _bullet(doc, b)
    if cv.education:
        doc.add_heading("Education", level=2)       # copied verbatim from the master CV
        for e in cv.education:
            _entry_line(doc, e.get(0), " | ".join(filter(None, e.fields[1:])))
            for b in e.bullets:
                _bullet(doc, b)
    if t.certifications:
        doc.add_heading("Certifications", level=2)
        full = {c.split("|")[0].strip().lower(): c for c in cv.certifications}
        for c in t.certifications:
            _bullet(doc, full.get(c.split("|")[0].strip().lower(), c).replace(" | ", ", "))
    if t.achievements:
        doc.add_heading("Achievements", level=2)
        for a in t.achievements:
            _bullet(doc, a)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    return path


def render_cover_letter(cv: MasterCV, letter: CoverLetter, job: Job, when: datetime, path: Path) -> Path:
    doc = _new_doc()
    _header(doc, cv)
    doc.add_paragraph()
    doc.add_paragraph(f"{when:%B} {when.day}, {when:%Y}")
    doc.add_paragraph(job.company)
    doc.add_paragraph()
    doc.add_paragraph(letter.salutation)
    for para in letter.paragraphs:
        p = doc.add_paragraph(para)
        p.paragraph_format.space_after = Pt(8)
        p.alignment = WD_ALIGN_PARAGRAPH.LEFT
    doc.add_paragraph(letter.sign_off)
    doc.add_paragraph(cv.name)
    path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(path)
    return path


# ---------------------------------------------------------------- PDF

def _soffice() -> str | None:
    for cand in ("soffice", "libreoffice", r"C:\Program Files\LibreOffice\program\soffice.exe"):
        found = shutil.which(cand) or (cand if Path(cand).exists() else None)
        if found:
            return found
    return None


def _word_to_pdf_windows(docx_paths: list[Path]) -> None:
    """Convert with a private, hidden Word instance (DispatchEx), so a Word window you have
    open is never touched. COM is initialised per call because the website runs this in a
    background thread."""
    import pythoncom
    import win32com.client

    pythoncom.CoInitialize()
    word = None
    try:
        word = win32com.client.DispatchEx("Word.Application")
        word.Visible = False
        word.DisplayAlerts = 0
        for d in docx_paths:
            doc = word.Documents.Open(str(d.resolve()), ReadOnly=True, AddToRecentFiles=False, Visible=False)
            try:
                doc.SaveAs2(str(d.with_suffix(".pdf").resolve()), FileFormat=17)   # 17 = PDF
            finally:
                doc.Close(SaveChanges=0)
    finally:
        if word is not None:
            word.Quit(SaveChanges=0)
        pythoncom.CoUninitialize()


def convert_to_pdf(docx_paths: list[Path]) -> tuple[list[Path], str | None]:
    """Convert .docx files to PDF next to them. Returns (pdfs, problem message or None)."""
    pdfs: list[Path] = []
    try:
        if sys.platform == "win32":
            _word_to_pdf_windows(docx_paths)
        else:
            from docx2pdf import convert   # uses Microsoft Word on macOS
            with contextlib.redirect_stderr(io.StringIO()):   # hide docx2pdf's progress bars
                for d in docx_paths:
                    convert(str(d), str(d.with_suffix(".pdf")))
        pdfs = [d.with_suffix(".pdf") for d in docx_paths if d.with_suffix(".pdf").exists()]
        if len(pdfs) == len(docx_paths):
            return pdfs, None
    except Exception as e:  # Word missing, COM error, not on Windows/macOS...
        logger.debug("Word PDF conversion failed: {}", e)

    office = _soffice()
    if office:
        try:
            for d in docx_paths:
                subprocess.run([office, "--headless", "--convert-to", "pdf", "--outdir", str(d.parent), str(d)],
                               check=True, capture_output=True, timeout=120)
            pdfs = [d.with_suffix(".pdf") for d in docx_paths if d.with_suffix(".pdf").exists()]
            if len(pdfs) == len(docx_paths):
                return pdfs, None
        except Exception as e:
            logger.debug("LibreOffice conversion failed: {}", e)
    return pdfs, ("PDF conversion is not available (needs Microsoft Word or LibreOffice). "
                  "Only .docx files were created.")


def write_job_json(path: Path, payload: dict) -> Path:
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False, default=str), encoding="utf-8")
    return path
