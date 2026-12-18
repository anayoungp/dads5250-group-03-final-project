"""Document extraction and context tests using in-memory files."""

import unittest
from io import BytesIO
from zipfile import BadZipFile

from docx import Document
from pypdf import PdfWriter
from pypdf.errors import PdfReadError
from pypdf.generic import DecodedStreamObject, DictionaryObject, NameObject

from src.document_service import (
    MAX_CONTEXT_CHARS,
    MAX_DOCUMENT_CHARS,
    MAX_FILE_SIZE,
    build_document_context,
    extract_document_text,
)


def upload(name, content):
    stream = BytesIO(content)
    stream.name = name
    return stream


def pdf(*lines, encrypted=False):
    """Create one page per ASCII line with a standard PDF font."""
    writer = PdfWriter()
    font = DictionaryObject({
        NameObject("/Type"): NameObject("/Font"),
        NameObject("/Subtype"): NameObject("/Type1"),
        NameObject("/BaseFont"): NameObject("/Helvetica"),
    })
    for line in lines:
        page = writer.add_blank_page(width=300, height=300)
        if line:
            page["/Resources"][NameObject("/Font")] = DictionaryObject({NameObject("/F1"): font})
            stream = DecodedStreamObject()
            stream.set_data(f"BT /F1 12 Tf 20 250 Td ({line}) Tj ET".encode("ascii"))
            page.replace_contents(stream)
    if encrypted:
        writer.encrypt("fixture", use_128bit=True, algorithm="RC4-128")
    file = upload("brief.pdf", b"")
    writer.write(file)
    return file


class ExtractionTests(unittest.TestCase):
    def test_utf8_bom_unicode_and_uppercase_extension(self):
        text = "Résumé — 東京 & <notes> 📅\nDue Friday"
        file = upload("计划.TXT", f"  {text}\n".encode("utf-8-sig"))
        self.assertEqual(extract_document_text(file), {"name": file.name, "text": text})

    def test_markdown_preserves_formatting(self):
        text = "# Plan\n\n- [ ] **Draft**\n- [x] Review"
        self.assertEqual(extract_document_text(upload("plan.md", text.encode()))["text"], text)

    def test_docx_paragraphs_and_table_cells(self):
        doc = Document()
        doc.add_paragraph("Project α")
        doc.add_paragraph(" ")
        doc.add_paragraph("Deliverables")
        table = doc.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "Owner"
        table.cell(0, 1).text = "Milestone"
        table.cell(1, 0).text = "Zoë"
        file = upload("brief.docx", b"")
        doc.save(file)
        self.assertEqual(extract_document_text(file)["text"],
                         "Project α\nDeliverables\nOwner\nMilestone\nZoë")

    def test_pdf_reads_pages_in_order(self):
        result = extract_document_text(pdf("Project brief", "Due on Friday"))
        self.assertEqual(result["text"].splitlines(), ["Project brief", "Due on Friday"])

    def test_password_protected_pdf(self):
        with self.assertRaisesRegex(ValueError, "password protected"):
            extract_document_text(pdf("Locked", encrypted=True))

    def test_unsupported_and_missing_extensions(self):
        for name in ("notes", "notes.csv", "notes.txt.exe"):
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, "Unsupported"):
                extract_document_text(upload(name, b"data"))

    def test_zero_byte_files(self):
        for extension in ("txt", "md", "docx", "pdf"):
            with self.subTest(extension=extension), self.assertRaisesRegex(ValueError, "empty"):
                extract_document_text(upload("empty." + extension, b""))

    def test_nonempty_files_without_readable_text(self):
        word = upload("empty.docx", b"")
        Document().save(word)
        for file in (upload("blank.txt", b" \t\n"), upload("blank.md", b"\xef\xbb\xbf"),
                     word, pdf("")):
            with self.subTest(name=file.name), self.assertRaisesRegex(ValueError, "No readable text"):
                extract_document_text(file)

    def test_malformed_documents(self):
        for name, data, error in (
            ("bad.txt", b"\xff", UnicodeDecodeError),
            ("bad.md", b"\x80", UnicodeDecodeError),
            ("bad.docx", b"broken archive", BadZipFile),
            ("bad.pdf", b"%PDF-1.4\ntruncated", PdfReadError),
        ):
            with self.subTest(name=name), self.assertRaises(error):
                extract_document_text(upload(name, data))

    def test_missing_file_or_upload_attributes(self):
        for invalid in (None, BytesIO(b"text"), "notes.txt"):
            with self.subTest(value=invalid), self.assertRaises((TypeError, ValueError, AttributeError)):
                extract_document_text(invalid)

    def test_ten_mib_boundary_in_bytes(self):
        self.assertEqual(MAX_FILE_SIZE, 10 * 1024 * 1024)
        data = b"x" * MAX_FILE_SIZE
        for size in (MAX_FILE_SIZE - 1, MAX_FILE_SIZE):
            with self.subTest(size=size):
                result = extract_document_text(upload("large.txt", data[:size]))
                self.assertEqual(result["text"], "x" * MAX_DOCUMENT_CHARS)
        with self.assertRaisesRegex(ValueError, "exceeds"):
            extract_document_text(upload("large.txt", data + b"x"))

    def test_document_limit_counts_characters(self):
        prefix = "界" * 20_000
        for text in (prefix, prefix + "extra"):
            result = extract_document_text(upload("notes.md", text.encode()))
            self.assertEqual(result["text"], prefix)


class DocumentContextTests(unittest.TestCase):
    def test_no_attachments(self):
        self.assertEqual(build_document_context([]), "")

    def test_labels_and_contents_stay_in_upload_order(self):
        documents = [{"name": "β.txt", "text": "First & foremost"},
                     {"name": "a.md", "text": "# Résumé"}]
        context = build_document_context(documents)
        self.assertEqual([line for line in context.splitlines() if line],
                         ["DOCUMENT: β.txt", "First & foremost", "DOCUMENT: a.md", "# Résumé"])

    def test_content_budget_splits_last_document_and_omits_later_ones(self):
        self.assertEqual(MAX_CONTEXT_CHARS, 40_000)
        documents = [{"name": "first.txt", "text": "甲" * 20_000},
                     {"name": "second.txt", "text": "乙" * 19_997},
                     {"name": "partial.txt", "text": "終章。excluded"},
                     {"name": "unused.txt", "text": "ignored"}]
        context = build_document_context(documents)
        self.assertEqual(context.count("甲"), 20_000)
        self.assertEqual(context.count("乙"), 19_997)
        self.assertTrue(context.rstrip().endswith("終章。"))
        self.assertNotIn("excluded", context)
        self.assertNotIn("unused.txt", context)
        self.assertEqual(documents[2]["text"], "終章。excluded")

    def test_exact_budget_does_not_add_empty_document_header(self):
        documents = [{"name": name, "text": "!" * MAX_DOCUMENT_CHARS}
                     for name in ("a.txt", "b.txt", "c.txt")]
        context = build_document_context(documents)
        self.assertEqual(context.count("!"), MAX_CONTEXT_CHARS)
        self.assertNotIn("c.txt", context)

    def test_invalid_context_entries_are_rejected(self):
        for documents in (None, [None], [{}], [{"name": "a"}], [{"text": "x"}],
                          [{"name": "a", "text": None}]):
            with self.subTest(documents=documents), self.assertRaises((TypeError, KeyError, ValueError)):
                build_document_context(documents)
