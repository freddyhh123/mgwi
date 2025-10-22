import io, json, magic, pdfplumber, re
from psycopg import connect
from common.config import S3_BUCKET,S3_ENDPOINT, db_connect, minio_client

def year_from_pdf_meta(pdf_bytes):
    try:
        import pikepdf, datetime as dt
        with pikepdf.Pdf.open(io.BytesIO(pdf_bytes)) as doc:
            info = doc.docinfo or {}
            for k in ("/CreationDate","/ModDate"):
                v = info.get(k)
                if isinstance(v, str):
                    m = re.search(r"D:(\d{4})", v) or re.search(r"(\d{4})", v)
                    if m: return int(m.group(1))
            # XMP
            md = doc.open_metadata()
            for k in ("xmp:CreateDate","xmp:ModifyDate","dc:date"):
                v = md.get(k)
                if v:
                    m = re.search(r"(\d{4})", str(v))
                    if m: return int(m.group(1))
    except Exception:
        pass
    return None


def extract_pdf_text(pdf_bytes):
    out = []
    with pdfplumber.open(io.BytesIO(pdf_bytes)) as pdf:
        for i, page in enumerate(pdf.pages, 1):
            txt = page.extract_text() or ""
            out.append(f"[PAGE {i}]\n{txt}")
    return "\n\n".join(out)

def guess_year(text):
    m = re.search(r"(20\d{2}|19\d{2})", text)
    return int(m.group(1)) if m else None  

def normalize_batch(minio_con, limit=25, agent_id: str | None = None):
    """Normalize raw intake rows.

    If agent_id is provided, only process rows for that agent.
    """
    m = minio_client()

    with db_connect() as conn:
        with conn.cursor() as cur:
            # grab raw items (optionally scoped to agent)
            if agent_id:
                cur.execute(
                    "SELECT id, sha256, agent_id, url, path, reason FROM intake WHERE status='raw' AND agent_id=%s LIMIT %s",
                    (agent_id, limit),
                )
            else:
                cur.execute("SELECT id, sha256, agent_id, url, path, reason FROM intake WHERE status='raw' LIMIT %s", (limit,))
            rows = cur.fetchall()

        for iid, sha, agent_id, url, path, reason in rows:
            # read original bytes from MinIO
            obj = minio_con.get_object(S3_BUCKET, f"agents/{agent_id}/raw/{sha}")
            b = obj.read()

            # MIME sniff
            ftype = magic.from_buffer(b, mime=True) or ""

            # Skip HTML (these are landing pages, not files)
            if "text/html" in ftype:
                with db_connect() as c2, c2.cursor() as cur2:
                    cur2.execute(
                        "UPDATE intake SET status='rejected', reason=%s WHERE id=%s",
                        (json.dumps({"error": "html_content"}), iid),
                    )
                    c2.commit()
                continue

            # Prepare text & doc_type
            if "pdf" in ftype:
                try:
                    text = []
                    with pdfplumber.open(io.BytesIO(b)) as pdf:
                        for i, page in enumerate(pdf.pages, 1):
                            txt = page.extract_text() or ""
                            text.append(f"[PAGE {i}]\n{txt}")
                    text = "\n\n".join(text)
                except Exception:
                    text = b.decode("utf-8", "ignore")
                doc_type = "pdf"
            else:
                # treat CSV/TSV/SDMX-CSV/plain as text (not archives)
                text = b.decode("utf-8", "ignore")
                doc_type = "csv" if any(x in ftype for x in ("csv", "tsv")) or url.endswith((".csv",".tsv",".sdmx",".sdmx.csv")) else "text"

            # Parse headers (if collector stored them in reason JSON)
            headers = {}
            try:
                meta = json.loads(reason) if isinstance(reason, str) else (reason or {})
                headers = meta.get("headers", {}) if isinstance(meta, dict) else {}
            except Exception:
                headers = {}

            # Detect year with robust priority chain
            yr = year_from_pdf_meta(b)

            # derive metadata
            pages = None
            word_count = None
            chars = None
            detected_title = None
            try:
                # count pages and words roughly
                if isinstance(text, str):
                    pages = text.count("[PAGE ")
                    chars = len(text)
                    words = re.findall(r"\w+", text)
                    word_count = len(words)
                    # pick first non-empty page header/body for a title candidate
                    mtitle = None
                    for part in text.split("\n\n"):
                        s = part.strip()
                        if s:
                            mtitle = s.splitlines()[0][:200]
                            break
                    detected_title = mtitle
            except Exception:
                pages = None
                word_count = None
                chars = None
                detected_title = None

            # write pending text
            norm_key = f"agents/{agent_id}/pending/{sha}.txt"
            m.put_object(S3_BUCKET, norm_key, io.BytesIO(text.encode()), len(text.encode()))

            meta_obj = {"mime": ftype, "headers": headers, "pages": pages, "word_count": word_count, "chars": chars}

            # Upsert pending row & flip status to 'pending'
            with db_connect() as conn2, conn2.cursor() as cur2:
                cur2.execute(
                    """
                    INSERT INTO pending_doc (intake_id, agent_id, detected_title, org, year, tier, license, doc_type, topics, text_path, meta)
                    VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
                    ON CONFLICT (intake_id) DO UPDATE
                      SET year=EXCLUDED.year,
                          doc_type=EXCLUDED.doc_type,
                          text_path=EXCLUDED.text_path,
                          meta=EXCLUDED.meta,
                          detected_title=COALESCE(EXCLUDED.detected_title, pending_doc.detected_title)
                    """,
                    (iid, agent_id, detected_title, None, yr, 1, "unknown", doc_type, ["manufacturing"], norm_key, json.dumps(meta_obj)))
                cur2.execute("UPDATE intake SET status='pending' WHERE id=%s", (iid,))
                conn2.commit()
                
                
if __name__ == "__main__":
    minio_con = minio_client()
    normalize_batch(minio_con=minio_con, limit=25)