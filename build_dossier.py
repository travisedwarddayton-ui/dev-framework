"""Compile the discovery-call DOSSIER PDF — the end deliverable.

Structure follows the DIKW hierarchy with a section each for:
    Data  →  Information  →  Knowledge  →  Wisdom
Embeds the generated artifacts (Data-Flow Diagram, Data Ontology, Development
Value Stream) and an LLM-written description of each diagram (via the VLM, which
sees the actual image).

    python build_dossier.py    # VLM must be serving on :8001
"""
import base64
import os

from openai import OpenAI
from PIL import Image as PILImage
from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER, TA_LEFT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm, mm
from reportlab.platypus import (HRFlowable, Image, PageBreak, Paragraph,
                                SimpleDocTemplate, Spacer, Table, TableStyle)

from framework_graph import COBIT5, DATA_REQUIREMENT_CHECKS

HERE = os.path.dirname(os.path.abspath(__file__))
DIAG = os.path.join(HERE, "video_test", "diagrams")
OUT = os.path.join(HERE, "video_test", "discovery_dossier.pdf")
DATE = os.environ.get("DOSSIER_DATE", "10 June 2026")

VLM = OpenAI(base_url=os.environ.get("VLM_BASE_URL", "http://127.0.0.1:8001/v1"),
             api_key="sk-local-vlm", timeout=120.0)
VLM_MODEL = os.environ.get("VLM_MODEL", "qwen2.5-vl-7b")

PAGE_W = A4[0] - 4 * cm   # usable width


def describe(png, kind):
    """LLM (VLM) description of a diagram image."""
    try:
        b64 = base64.b64encode(open(png, "rb").read()).decode()
        prompt = (f"This is a {kind} produced from a software discovery call. "
                  "In 3-4 sentences, describe what it shows and the key insight "
                  "a stakeholder should take from it. Be specific to its content.")
        r = VLM.chat.completions.create(
            model=VLM_MODEL, temperature=0, max_tokens=320,
            messages=[{"role": "user", "content": [
                {"type": "text", "text": prompt},
                {"type": "image_url",
                 "image_url": {"url": f"data:image/png;base64,{b64}"}}]}])
        return r.choices[0].message.content.strip()
    except Exception as e:
        return f"(LLM description unavailable: {e})"


# ── styles ──────────────────────────────────────────────────────────────
ss = getSampleStyleSheet()
H1 = ParagraphStyle("H1", parent=ss["Heading1"], fontSize=20, spaceAfter=6,
                    textColor=colors.HexColor("#1f2430"))
H2 = ParagraphStyle("H2", parent=ss["Heading2"], fontSize=15,
                    textColor=colors.HexColor("#2a4d53"), spaceBefore=10, spaceAfter=4)
BODY = ParagraphStyle("BODY", parent=ss["BodyText"], fontSize=10.5, leading=15)
CAP = ParagraphStyle("CAP", parent=BODY, fontSize=9.5,
                     textColor=colors.HexColor("#444"), leftIndent=4)
SMALL = ParagraphStyle("SMALL", parent=BODY, fontSize=9,
                       textColor=colors.HexColor("#555"))
TITLE = ParagraphStyle("TITLE", parent=ss["Title"], fontSize=28, leading=32)
SUB = ParagraphStyle("SUB", parent=ss["Normal"], fontSize=13, alignment=TA_CENTER,
                     textColor=colors.HexColor("#2a4d53"))


def rule():
    return HRFlowable(width="100%", thickness=1.1,
                      color=colors.HexColor("#aebc4f"), spaceBefore=8, spaceAfter=4)


def diagram(png, max_w=PAGE_W):
    w, h = PILImage.open(png).size
    iw = min(max_w, w * 0.75)
    return Image(png, width=iw, height=iw * h / w)


def kv_table(rows, col0=5.0 * cm):
    t = Table([[Paragraph(f"<b>{k}</b>", SMALL), Paragraph(v, SMALL)] for k, v in rows],
              colWidths=[col0, PAGE_W - col0])
    t.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("LINEBELOW", (0, 0), (-1, -1), 0.4, colors.HexColor("#e0e0e0")),
        ("TOPPADDING", (0, 0), (-1, -1), 3), ("BOTTOMPADDING", (0, 0), (-1, -1), 3)]))
    return t


def section_band(letter, title, subtitle):
    band = Table([[Paragraph(f"<font color='white'><b>{letter}</b></font>", H1),
                   Paragraph(f"<font color='white'><b>{title}</b></font><br/>"
                             f"<font color='#e6eccd' size=10>{subtitle}</font>",
                             ParagraphStyle("b", parent=BODY))]],
                 colWidths=[2.2 * cm, PAGE_W - 2.2 * cm])
    band.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, -1), colors.HexColor("#3d6b73")),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 8), ("BOTTOMPADDING", (0, 0), (-1, -1), 8),
        ("LEFTPADDING", (0, 0), (-1, -1), 10)]))
    return band


def build(descriptions=None):
    d = descriptions or {}
    print("compiling dossier…", flush=True)
    desc_dfd = d.get("dfd") or describe(
        os.path.join(DIAG, "data_flow_diagram.png"), "data-flow diagram")
    desc_onto = d.get("onto") or describe(
        os.path.join(DIAG, "data_ontology.png"), "data ontology diagram")
    desc_vs = d.get("vs") or describe(
        os.path.join(DIAG, "value_stream_sportsbook.png"),
        "SAFe development value stream")

    story = []
    # cover
    story += [Spacer(1, 4 * cm),
              Paragraph("Discovery Call Dossier", TITLE), Spacer(1, 6),
              Paragraph("Reconstructed value chain — Data · Information · "
                        "Knowledge · Wisdom", SUB), Spacer(1, 1.5 * cm),
              kv_table([("Source", "video1807616061.mp4 (34 min)"),
                        ("Compiled", DATE),
                        ("Pipeline", "capture → embed → analyse frames → "
                                     "requirements → assemble canonical model"),
                        ("Domain", "Sportsbook deposit automation (manual ledger "
                                   "→ automated)")]),
              PageBreak()]

    # executive summary
    story += [Paragraph("Executive Summary", H1), rule(),
              Paragraph("This dossier reconstructs the client's information value "
                        "chain from a recorded discovery call. The call describes a "
                        "manual deposit-to-ledger process the client wants automated. "
                        "Evidence was extracted (transcript, screen frames, "
                        "embeddings), assessed against data and information-quality "
                        "requirements, and assembled into a canonical model rendered "
                        "as three artifacts: a data-flow diagram, a data ontology, "
                        "and a development value stream. Findings are organised below "
                        "across the DIKW hierarchy.", BODY), PageBreak()]

    # DATA
    story += [section_band("D", "Data", "Raw signal captured from the call"), Spacer(1, 8)]
    story += [Paragraph("Capture", H2),
              kv_table([("Video", "1440×900, 25 fps, 34 min"),
                        ("Frames", "2,046 analysed @ 1 fps (100%) — Qwen2.5-VL"),
                        ("Transcript", "266 timestamped lines (faster-whisper)"),
                        ("Embeddings", "4,096-d text vectors (Qwen3-Embedding-8B)")])]
    story += [Paragraph("Data requirements assessed", H2)]
    story += [kv_table([(n, d) for n, d in DATA_REQUIREMENT_CHECKS], col0=4.2 * cm)]
    story += [Paragraph("Artifact — Data Flow Diagram", H2), diagram(
        os.path.join(DIAG, "data_flow_diagram.png")), Spacer(1, 4),
        Paragraph("<b>LLM description.</b> " + desc_dfd, CAP), PageBreak()]

    # INFORMATION
    story += [section_band("I", "Information", "Data in context, with quality criteria"),
              Spacer(1, 8)]
    story += [Paragraph("Information quality — COBIT 5 criteria", H2)]
    for cat in ("intrinsic", "contextual", "security"):
        items = ", ".join(f"{n} ({r})" for n, r in COBIT5[cat])
        story += [Paragraph(f"<b>{cat.capitalize()}:</b> {items}", SMALL), Spacer(1, 2)]
    story += [Spacer(1, 4), Paragraph("Artifact — Data Ontology", H2),
              diagram(os.path.join(DIAG, "data_ontology.png")), Spacer(1, 4),
              Paragraph("<b>LLM description.</b> " + desc_onto, CAP), PageBreak()]

    # KNOWLEDGE
    story += [section_band("K", "Knowledge", "Assembled value chain — how value is created"),
              Spacer(1, 8)]
    story += [Paragraph("Canonical entities (this call)", H2),
              kv_table([("DataSource", "Sportsbook platform, Payment provider"),
                        ("Dataset", "Deposit transactions, Ledger"),
                        ("Transformation", "Deposit automation (replaces manual entry)"),
                        ("InformationProduct", "Deposit reconciliation report"),
                        ("Consumer", "Sportsbook operations"),
                        ("Actor / System", "Ops agent; Operational database")])]
    story += [Paragraph("Artifact — Development Value Stream", H2),
              diagram(os.path.join(DIAG, "value_stream_sportsbook.png")), Spacer(1, 4),
              Paragraph("<b>LLM description.</b> " + desc_vs, CAP), PageBreak()]

    # WISDOM
    story += [section_band("W", "Wisdom", "Applied judgement — what to do"), Spacer(1, 8)]
    recs = [
        ("Automate the deposit→ledger step",
         "The single manual transformation (operator entering deposits and "
         "building the ledger) is the highest-value automation target — it is the "
         "bottleneck the client explicitly raised."),
        ("Treat the ledger as the controlled information product",
         "Apply Veracity/Currency controls (COBIT) at the ledger and reconciliation "
         "report; that is where trust in the value chain is won or lost."),
        ("Integrate at Core Banking-equivalent (Operational DB)",
         "Most steps converge on the operational database — make it the system of "
         "record the automation writes to idempotently."),
        ("Stand up the canonical model in FalkorDB",
         "Persist entities + flows so subsequent calls accrete into one reusable "
         "knowledge graph rather than isolated notes."),
    ]
    for t, b in recs:
        story += [Paragraph(f"• <b>{t}</b>", BODY),
                  Paragraph(b, ParagraphStyle("r", parent=SMALL, leftIndent=12,
                                              spaceAfter=6))]
    story += [Spacer(1, 6),
              Paragraph("Engineering principles enforced: modularity, security, "
                        "idempotency, scalability.", SMALL)]

    doc = SimpleDocTemplate(OUT, pagesize=A4, topMargin=2 * cm, bottomMargin=2 * cm,
                            leftMargin=2 * cm, rightMargin=2 * cm,
                            title="Discovery Call Dossier")
    doc.build(story)
    print("DOSSIER:", OUT, f"({os.path.getsize(OUT)//1024} KB)")
    return OUT


if __name__ == "__main__":
    build()
