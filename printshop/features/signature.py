"""Signature Verification and the verified-copy (Print-to-PDF style) output."""
from printshop.config import (
    ACCENT, ACCENT_H, BG, BORDER, CARD_BG, DANGER, FONT, GHOST, GHOST_H, MUTED, OK,
    PANEL, TEXT, WARN, datetime, filedialog, hashlib, io, logging, messagebox, os,
    ssl, tempfile, tk,
)
from printshop.utils import PasswordDialog, center_window, flat_button, open_file


# ------------------------------------------------------ signature verification
import hashlib
import logging
import ssl

HAS_SIG = False
SIG_IMPORT_ERROR = ""
PdfFileReader = validate_pdf_signature = ValidationContext = asn1_x509 = asn1_pem = None


def load_sig_libs():
    """(Re)load the signature libraries. Returns "" on success, else the reason it failed."""
    global HAS_SIG, SIG_IMPORT_ERROR, PdfFileReader, validate_pdf_signature
    global ValidationContext, asn1_x509, asn1_pem
    try:
        from pyhanko.pdf_utils.reader import PdfFileReader as _R
        from pyhanko.sign.validation import validate_pdf_signature as _V
        from pyhanko_certvalidator import ValidationContext as _C
        from asn1crypto import x509 as _x
        from asn1crypto import pem as _p
        PdfFileReader, validate_pdf_signature, ValidationContext = _R, _V, _C
        asn1_x509, asn1_pem = _x, _p
        logging.getLogger("pyhanko").setLevel(logging.CRITICAL)
        logging.getLogger("pyhanko_certvalidator").setLevel(logging.CRITICAL)
        HAS_SIG, SIG_IMPORT_ERROR = True, ""
    except Exception as exc:            # the other tools keep working without it
        HAS_SIG = False
        SIG_IMPORT_ERROR = f"{type(exc).__name__}: {exc}"[:300]
    return SIG_IMPORT_ERROR


load_sig_libs()

TRUST_DIR = os.path.join(os.path.expanduser("~"), ".idcardprinter", "trusted_certs")
_SYS_ROOTS = None

# status -> (colour, glyph)
SIG_STYLE = {
    "valid": (OK, "✔"),
    "unknown": (WARN, "?"),
    "invalid": (DANGER, "✖"),
    "none": ("#64748b", "–"),
    "error": (DANGER, "!"),
    "locked": (WARN, "🔒"),
}
TRUST_REASONS = {
    "NO_CERTIFICATE_CHAIN_FOUND": "The signer's certificate does not chain to any certificate in your trusted list.",
    "NO_TRUST_ANCHOR": "The signer's certificate does not chain to any certificate in your trusted list.",
    "REVOKED": "The signer's certificate has been revoked.",
    "EXPIRED": "The signer's certificate has expired.",
    "NOT_YET_VALID": "The signer's certificate is not valid yet.",
}


def cert_fingerprint(cert):
    return hashlib.sha256(cert.dump()).hexdigest().upper()


def pretty_fp(fp):
    return ":".join(fp[i:i + 2] for i in range(0, len(fp), 2))


def _name_part(name, key):
    try:
        v = name.native.get(key)
        if isinstance(v, (list, tuple)):
            v = ", ".join(str(x) for x in v)
        return str(v) if v else ""
    except Exception:
        return ""


def cert_label(cert):
    return _name_part(cert.subject, "common_name") or cert.subject.human_friendly


def load_user_trusted():
    """Certificates the user chose to trust: [(path, asn1crypto cert), ...]."""
    out = []
    if os.path.isdir(TRUST_DIR):
        for fn in sorted(os.listdir(TRUST_DIR)):
            if fn.lower().endswith(".der"):
                path = os.path.join(TRUST_DIR, fn)
                try:
                    with open(path, "rb") as fh:
                        out.append((path, asn1_x509.Certificate.load(fh.read())))
                except Exception:
                    pass
    return out


def trust_certificate(cert):
    os.makedirs(TRUST_DIR, exist_ok=True)
    path = os.path.join(TRUST_DIR, cert_fingerprint(cert)[:32] + ".der")
    with open(path, "wb") as fh:
        fh.write(cert.dump())
    return path


def system_roots():
    """Trusted root certificates of this computer (the Windows store, like Adobe's
    'trust Windows certificates' option; certifi's bundle elsewhere)."""
    global _SYS_ROOTS
    if _SYS_ROOTS is not None:
        return _SYS_ROOTS
    roots = []
    try:
        if hasattr(ssl, "enum_certificates"):                 # Windows
            for der, enc, _trust in ssl.enum_certificates("ROOT"):
                if enc == "x509_asn":
                    try:
                        roots.append(asn1_x509.Certificate.load(der))
                    except Exception:
                        pass
        else:
            import certifi
            with open(certifi.where(), "rb") as fh:
                data = fh.read()
            for _t, _h, der in asn1_pem.unarmor(data, multiple=True):
                try:
                    roots.append(asn1_x509.Certificate.load(der))
                except Exception:
                    pass
    except Exception:
        pass
    _SYS_ROOTS = roots
    return roots


def build_context(online=False, moment=None):
    roots = list(system_roots()) + [c for _p, c in load_user_trusted()]
    kw = {"moment": moment} if moment is not None else {}
    return ValidationContext(trust_roots=roots, allow_fetching=bool(online),
                             revocation_mode="soft-fail", **kw)


class SigResult:
    def __init__(self):
        self.field = ""
        self.revision = None
        self.status = "unknown"       # valid | unknown | invalid
        self.headline = ""
        self.notes = []
        self.signer = ""
        self.org = ""
        self.issuer = ""
        self.signed_at = None
        self.reason = ""
        self.location = ""
        self.contact = ""
        self.valid_from = None
        self.valid_to = None
        self.fingerprint = ""
        self.serial = ""
        self.doc_note = ""
        self.ts_note = ""
        self.signer_cert = None
        self.root_cert = None

    def rows(self):
        fmt = lambda d: d.astimezone().strftime("%d %b %Y, %I:%M %p") if d else ""
        out = [("Signed by", self.signer + (f"  ({self.org})" if self.org else "")),
               ("Issued by", self.issuer),
               ("Signed on", fmt(self.signed_at)),
               ("Reason", self.reason), ("Location", self.location), ("Contact", self.contact),
               ("Document", self.doc_note), ("Time stamp", self.ts_note),
               ("Certificate valid",
                f"{self.valid_from:%d %b %Y} – {self.valid_to:%d %b %Y}" if self.valid_from and self.valid_to else ""),
               ("SHA-256", " ".join(self.fingerprint[i:i + 4] for i in range(0, len(self.fingerprint), 4)))]
        return [(k, v) for k, v in out if v]


class PdfReport:
    def __init__(self, path):
        self.path = path
        self.name = os.path.basename(path)
        self.sigs = []
        self.error = ""
        self.needs_install = False
        self.needs_password = False
        self.encrypted = False

    @property
    def status(self):
        if self.needs_password:
            return "locked"
        if self.error:
            return "error"
        if not self.sigs:
            return "none"
        states = [s.status for s in self.sigs]
        if "invalid" in states:
            return "invalid"
        if "unknown" in states:
            return "unknown"
        return "valid"

    def banner(self):
        st = self.status
        n = len(self.sigs)
        count = {s: sum(1 for x in self.sigs if x.status == s) for s in ("valid", "unknown", "invalid")}
        if st == "locked":
            return ("This PDF is password-protected.",
                    "That password was not correct. Try again." if "not correct" in self.error
                    else "Enter the password to check its signatures.")
        if st == "error":
            return "Could not read this PDF.", self.error
        if st == "none":
            return "This document has no digital signatures.", "Nothing to verify."
        parts = [f"{count[k]} {label}" for k, label in
                 (("valid", "valid"), ("unknown", "unknown"), ("invalid", "invalid")) if count[k]]
        sub = f"{n} signature{'s' if n != 1 else ''}: " + ", ".join(parts)
        if st == "valid":
            return "Signed and all signatures are valid.", sub
        if st == "unknown":
            return ("Signed, but the validity of at least one signature is UNKNOWN.",
                    sub + ".  The signer is not in your trusted list yet.")
        return "At least one signature is INVALID.", sub


def _validate_sha1_variant(sig, vc):
    """Legacy /adbe.pkcs7.sha1 signatures (used by some Indian government PDFs): the PKCS#7 carries the
    SHA-1 of the signed byte range as its content. pyHanko only knows the detached form, so check the
    byte-range digest ourselves and let pyHanko check the signature, certificate and trust."""
    import hashlib
    from asn1crypto import cms
    from pyhanko.sign.validation import pdf_embedded as pe
    sd = cms.ContentInfo.load(sig.pkcs7_content)["content"]
    eci = sd["encap_content_info"]
    econtent = bytes(eci["content"])
    br = list(sig.byte_range)
    stream = sig.reader.stream
    h = hashlib.sha1()
    for off, ln in ((br[0], br[1]), (br[2], br[3])):
        stream.seek(off)
        h.update(stream.read(ln))
    intact = h.digest() == econtent
    md_name = sd["signer_infos"][0]["digest_algorithm"]["algorithm"].native
    raw = hashlib.new(md_name, econtent).digest()
    sd["encap_content_info"] = cms.ContentInfo({"content_type": eci["content_type"].native})
    orig_sd, orig_cd, orig_vs = sig.signed_data, sig.__dict__.get("compute_digest"), pe._validate_subfilter
    sig.signed_data = sd
    sig.compute_digest = lambda: raw
    pe._validate_subfilter = lambda *a, **k: None
    try:
        st = validate_pdf_signature(sig, vc, ts_validation_context=vc)
    finally:
        pe._validate_subfilter = orig_vs
        sig.signed_data = orig_sd
        if orig_cd is None:
            sig.__dict__.pop("compute_digest", None)
        else:
            sig.compute_digest = orig_cd
    return st, intact


def _verify_one(sig, vc):
    r = SigResult()
    r.field = str(getattr(sig, "field_name", "") or "")
    r.revision = getattr(sig, "signed_revision", None)
    try:
        so = sig.sig_object
        for attr, key in (("reason", "/Reason"), ("location", "/Location"), ("contact", "/ContactInfo")):
            try:
                v = so.get(key)
                setattr(r, attr, str(v) if v else "")
            except Exception:
                pass
    except Exception:
        pass
    try:
        embedded = list(getattr(sig, "other_embedded_certs", None) or [])
    except Exception:
        embedded = []

    def fill_cert(cert):
        r.signer_cert = cert
        r.signer = cert_label(cert)
        r.org = _name_part(cert.subject, "organization_name")
        r.issuer = cert_label_issuer(cert)
        r.fingerprint = cert_fingerprint(cert)
        r.serial = f"{cert.serial_number:X}"
        try:
            v = cert["tbs_certificate"]["validity"]
            r.valid_from, r.valid_to = v["not_before"].native, v["not_after"].native
        except Exception:
            pass
        for c in embedded:                                   # a self-issued CA in the chain
            try:
                if c.subject == c.issuer and cert_fingerprint(c) != r.fingerprint:
                    r.root_cert = c
                    break
            except Exception:
                pass

    try:
        sha1_form = str(sig.sig_object.get("/SubFilter", "")) == "/adbe.pkcs7.sha1"

        def run(ctx):
            if sha1_form:
                return _validate_sha1_variant(sig, ctx)
            return validate_pdf_signature(sig, ctx, ts_validation_context=ctx), True

        st, sha1_intact = run(vc)
        if sha1_form:
            r.notes.append("Older signature format (adbe.pkcs7.sha1), checked with its SHA-1 digest.")
        if st.intact and st.valid and not st.trusted:
            # A certificate that has expired SINCE signing still proves the signature if it was valid at
            # signing time (that is what long-term validation means). Re-check at the signing time.
            when = getattr(st, "signer_reported_dt", None)
            cert_end = None
            try:
                cert_end = st.signing_cert["tbs_certificate"]["validity"]["not_after"].native
            except Exception:
                pass
            now_utc = datetime.datetime.now(datetime.timezone.utc)
            if when is not None and cert_end is not None and cert_end < now_utc and when <= cert_end:
                st2, ok2 = run(build_context(False, when))
                if st2.trusted:
                    st, sha1_intact = st2, ok2
                    r.notes.append("The signer's certificate has expired since, but it was valid when the "
                                   "document was signed (the signing time is the one recorded by the signer).")
    except Exception as exc:                                  # unsupported / damaged signature
        try:
            fill_cert(sig.signer_cert)
        except Exception:
            pass
        r.status = "unknown"
        r.headline = "This signature could not be checked."
        r.notes.append(str(exc)[:300])
        return r

    fill_cert(st.signing_cert)
    r.signed_at = getattr(st, "signer_reported_dt", None)
    ts = getattr(st, "timestamp_validity", None)
    if ts is not None:
        ok = getattr(ts, "intact", False) and getattr(ts, "valid", False) and getattr(ts, "trusted", False)
        r.ts_note = "Signed with a valid, trusted time stamp" if ok else "Time stamp present but could not be trusted"

    mod = st.modification_level.name if getattr(st, "modification_level", None) is not None else ""
    cov = st.coverage.name if getattr(st, "coverage", None) is not None else ""
    docmdp_bad = getattr(st, "docmdp_ok", None) is False
    if cov == "ENTIRE_FILE":
        r.doc_note = "No changes have been made since this signature was applied."
    elif mod == "OTHER" or docmdp_bad:
        r.doc_note = "The document was changed after signing in ways that are not allowed."
    elif mod in ("NONE", "FORM_FILLING", "ANNOTATIONS", ""):
        r.doc_note = ("Only permitted changes (extra signatures, form filling or comments) were added "
                      "after this signature.")
    else:
        r.doc_note = "This signature does not cover the whole document."

    if not st.intact or not sha1_intact:
        r.status = "invalid"
        r.headline = "Signature is INVALID."
        r.notes.append("The document was altered or corrupted after it was signed.")
    elif not st.valid:
        r.status = "invalid"
        r.headline = "Signature is INVALID."
        r.notes.append("The signature's cryptographic check failed.")
    elif getattr(st, "revoked", False):
        r.status = "invalid"
        r.headline = "The signer's certificate has been REVOKED."
    elif mod == "OTHER" or docmdp_bad:
        r.status = "invalid"
        r.headline = "Signature is valid, but the document was ALTERED after signing."
    elif not st.trusted:
        r.status = "unknown"
        r.headline = "Signature is valid, but the signer's identity is UNKNOWN."
        ind = getattr(st, "trust_problem_indic", None)
        key = getattr(ind, "name", str(ind or ""))
        r.notes.append(TRUST_REASONS.get(key, TRUST_REASONS["NO_TRUST_ANCHOR"]))
    elif cov in ("UNCLEAR",):
        r.status = "unknown"
        r.headline = "Signature is valid, but it is unclear what it covers."
    else:
        r.status = "valid"
        r.headline = "Signature is VALID — the signer's identity is trusted."
    return r


def cert_label_issuer(cert):
    return _name_part(cert.issuer, "common_name") or cert.issuer.human_friendly


def verify_pdf(path, online=False, password=""):
    rep = PdfReport(path)
    if not HAS_SIG:
        rep.needs_install = True
        rep.error = ("Signature checking is not available yet — the pyhanko package could not be loaded "
                     f"({SIG_IMPORT_ERROR}).  Click “Install pyhanko now”.")
        return rep
    try:
        with open(path, "rb") as fh:
            reader = PdfFileReader(fh)
            rep.encrypted = bool(reader.encrypted)
            if reader.encrypted:
                try:
                    res = reader.decrypt(password or "")
                    unlocked = getattr(getattr(res, "status", None), "name", "FAILED") != "FAILED"
                except Exception:
                    unlocked = False
                if not unlocked:
                    rep.needs_password = True
                    rep.error = "That password is not correct." if password else "This PDF is password-protected."
                    return rep
            sigs = list(reader.embedded_signatures)
            if not sigs:                       # some PDFs hide the field from /AcroForm: look everywhere
                sigs = _scan_sig_fields(reader)
            vc = build_context(online)
            for s in sigs:
                rep.sigs.append(_verify_one(s, vc))
        if not rep.sigs and not rep.error:
            try:
                with open(path, "rb") as fh:
                    raw = fh.read()
                if b"/ByteRange" in raw or b"/adbe.pkcs7" in raw or b"/ETSI.CAdES" in raw:
                    rep.error = ("This file contains a digital signature, but this app could not read it "
                                 "(unusual structure). Check Edge/Acrobat, or send the file so it can be supported.")
                elif b"/Sig" in raw or b"/SigFlags" in raw:
                    rep.error = ("This file has a signature field but no signature data inside the file itself "
                                 "(it was probably re-saved or printed, which removes signatures). "
                                 "Please open the ORIGINAL downloaded PDF.")
            except Exception:
                pass
    except Exception as exc:
        rep.error = f"{type(exc).__name__}: {exc}"[:300]
    return rep


def _scan_sig_fields(reader):
    """Find signature fields by looking at every object, not just /AcroForm /Fields."""
    from pyhanko.pdf_utils import generic
    from pyhanko.sign.validation.pdf_embedded import EmbeddedPdfSignature
    found, seen = [], set()
    refs = []
    try:                                        # every object number the file declares (incl. object streams)
        size = int(reader.trailer["/Size"])
        refs = [generic.Reference(n, 0, reader) for n in range(1, size + 1)]
    except Exception:
        pass
    try:
        for r in range(reader.xrefs.total_revisions):
            refs += list(reader.xrefs.explicit_refs_in_revision(r))
    except Exception:
        pass
    for ref in refs:
        try:
            obj = reader.get_object(ref, never_decrypt=False) if hasattr(reader, "get_object") else None
            if not isinstance(obj, generic.DictionaryObject):
                continue
            ft = obj["/FT"] if "/FT" in obj else None
            if ft is None and "/Parent" in obj:
                par = obj["/Parent"]
                ft = par["/FT"] if "/FT" in par else None
            v = obj["/V"] if "/V" in obj else None
            if str(ft) != "/Sig" or not isinstance(v, generic.DictionaryObject) or "/ByteRange" not in v:
                continue
            key = tuple(v["/ByteRange"])
            if key in seen:
                continue
            seen.add(key)
            name = str(obj["/T"]) if "/T" in obj else f"Signature{len(found) + 1}"
            found.append(EmbeddedPdfSignature(reader, obj, name))
        except Exception:
            continue
    return found


def report_text(rep):
    title, sub = rep.banner()
    lines = ["Signature verification report", f"File: {rep.path}",
             f"Checked: {datetime.datetime.now():%d %b %Y, %I:%M %p}", "", title, sub, ""]
    for i, s in enumerate(rep.sigs, 1):
        lines += [f"--- Signature {i}  [{s.status.upper()}]  field: {s.field or '-'}", s.headline]
        lines += [f"  {n}" for n in s.notes]
        lines += [f"  {k}: {v}" for k, v in s.rows()]
        lines.append("")
    return "\n".join(lines)


# ----------------------------------------------- unlocked, verified printable copy
HAS_PYPDF = False
STAMP_RGB = {"valid": (0.13, 0.77, 0.37), "unknown": (0.96, 0.62, 0.04), "invalid": (0.94, 0.27, 0.27)}
STAMP_DARK = {"valid": (0.05, 0.50, 0.22), "unknown": (0.66, 0.38, 0.0), "invalid": (0.75, 0.1, 0.1)}
STAMP_TEXT = {"valid": "Signature verified", "unknown": "Signer not trusted", "invalid": "Signature INVALID"}


def load_copy_libs():
    global HAS_PYPDF
    try:
        import pypdf as _pp
        HAS_PYPDF = bool(_pp.__version__)
    except Exception:
        HAS_PYPDF = False
    return HAS_PYPDF


load_copy_libs()


def _latin(text):
    return str(text).encode("latin-1", "replace").decode("latin-1")


def _wrap_text(text, font, size, width):
    from reportlab.pdfbase.pdfmetrics import stringWidth
    lines, cur = [], ""
    for word in _latin(text).split():
        trial = (cur + " " + word).strip()
        if cur and stringWidth(trial, font, size) > width:
            lines.append(cur)
            cur = word
        else:
            cur = trial
    if cur:
        lines.append(cur)
    return lines or [""]


def _draw_status_icon(c, status, cx, cy, r):
    col = STAMP_RGB[status]
    c.setFillColorRGB(*col)
    c.circle(cx, cy, r, stroke=0, fill=1)
    c.setStrokeColorRGB(1, 1, 1)
    c.setLineWidth(max(0.8, r * 0.22))
    c.setLineCap(1)
    c.setLineJoin(1)
    if status == "valid":
        p = c.beginPath()
        p.moveTo(cx - 0.48 * r, cy - 0.02 * r)
        p.lineTo(cx - 0.12 * r, cy - 0.40 * r)
        p.lineTo(cx + 0.50 * r, cy + 0.38 * r)
        c.drawPath(p, stroke=1, fill=0)
    elif status == "invalid":
        k = 0.38 * r
        c.line(cx - k, cy - k, cx + k, cy + k)
        c.line(cx - k, cy + k, cx + k, cy - k)
    else:
        c.setFillColorRGB(1, 1, 1)
        c.setFont("Helvetica-Bold", r * 1.5)
        c.drawCentredString(cx, cy - r * 0.5, "?")


SIG_CAPTION = {"valid": "Signature valid", "unknown": "Signature not verified", "invalid": "Signature invalid"}

# The stamp is laid out on a 780 x 466 "design" canvas measured from Adobe's own rendering of a
# verified signature, then scaled to fit the signature box of the PDF.
STAMP_W, STAMP_H = 780.0, 466.0
CAP_SIZE, CAP_CENTER_X, CAP_BASE = 89.35, 381.5, 135.0       # "Signature valid"
DET_SIZE, DET_X, DET_BASE, DET_PITCH, DET_WRAP = 41.1, 106.0, 229.0, 41.3, 556.0
TICK_POLY = [(473, 109), (352, 298), (287, 230), (261, 264), (355, 358), (509, 137)]
TICK_GREEN = (0.0, 0.698, 0.231)
TICK_SHADOW = (10.0, 15.0)
TICK_OUTLINE = 5.0


def _tz_label(d):
    off = d.utcoffset()
    if off is None:
        return ""
    if off == datetime.timedelta(hours=5, minutes=30):
        return "IST"
    z = f"{d:%z}"
    return z[:3] + ":" + z[3:]


def _draw_mark(c, status, T, k):
    """Adobe-style mark with black outline and hard black shadow. T maps design px -> PDF."""
    sx, sy = TICK_SHADOW
    c.saveState()
    c.setLineJoin(0)
    c.setLineCap(1)
    if status == "valid":
        def poly(dx, dy):
            p = c.beginPath()
            for i, (x, y) in enumerate(TICK_POLY):
                X, Y = T(x + dx, y + dy)
                p.moveTo(X, Y) if i == 0 else p.lineTo(X, Y)
            p.close()
            return p
        c.setFillColorRGB(0, 0, 0)
        c.setStrokeColorRGB(0, 0, 0)
        c.setLineWidth(TICK_OUTLINE * k)
        c.drawPath(poly(sx, sy), stroke=1, fill=1)
        c.setFillColorRGB(*TICK_GREEN)
        c.drawPath(poly(0, 0), stroke=1, fill=1)
    elif status == "invalid":
        for dx, dy, wd, col in ((sx, sy, 44, (0, 0, 0)), (0, 0, 44, (0, 0, 0)), (0, 0, 30, (0.86, 0.1, 0.1))):
            c.setStrokeColorRGB(*col)
            c.setLineWidth(wd * k)
            (x1, y1), (x2, y2) = T(300 + dx, 135 + dy), T(480 + dx, 350 + dy)
            c.line(x1, y1, x2, y2)
            (x1, y1), (x2, y2) = T(480 + dx, 135 + dy), T(300 + dx, 350 + dy)
            c.line(x1, y1, x2, y2)
    else:                                                    # unknown: yellow question mark
        size = 330 * k
        for dx, dy, fill in ((sx, sy, (0, 0, 0)), (0, 0, (0.98, 0.80, 0.05))):
            t = c.beginText()
            t.setTextRenderMode(2)
            t.setFont("Helvetica-Bold", size)
            t.setTextOrigin(*T(285 + dx, 358 + dy))
            c.setFillColorRGB(*fill)
            c.setStrokeColorRGB(0, 0, 0)
            c.setLineWidth(TICK_OUTLINE * k)
            t.textOut("?")
            c.drawText(t)
    c.restoreState()


def _draw_stamp(c, rect, sr, checked_on, show_checked=False):
    """Adobe-looking replacement for the signature box. It shows the TRUE result of the check."""
    from reportlab.pdfbase.pdfmetrics import stringWidth
    x0, y0, x1, y1 = rect
    w, h = x1 - x0, y1 - y0
    c.setFillColorRGB(1, 1, 1)
    c.rect(x0, y0, w, h, stroke=0, fill=1)                  # hide whatever was there before

    paras = [f"Digitally signed by {sr.signer or 'Unknown signer'}"]
    if sr.signed_at:
        d = sr.signed_at.astimezone()
        paras.append(f"Date: {d:%Y.%m.%d %H:%M:%S} {_tz_label(d)}".rstrip())
    lines = [t for par in paras for t in _wrap_text(par, "Helvetica", DET_SIZE, DET_WRAP)]
    design_h = max(STAMP_H, DET_BASE + DET_PITCH * (len(lines) - 1) + 72)
    k = min(w / STAMP_W, h / design_h)
    ox = x0 + (w - STAMP_W * k) / 2
    top = y1 - (h - design_h * k) / 2
    T = lambda x, y: (ox + x * k, top - y * k)

    cap = SIG_CAPTION[sr.status]
    cs = min(CAP_SIZE, 591.0 / stringWidth(cap, "Helvetica", 1))

    _draw_mark(c, sr.status, T, k)                           # mark first, text on top (as in Adobe)
    c.setFillColorRGB(0, 0, 0)
    c.setFont("Helvetica", cs * k)
    c.drawCentredString(T(CAP_CENTER_X, CAP_BASE)[0], T(CAP_CENTER_X, CAP_BASE)[1], _latin(cap))
    c.setFont("Helvetica", DET_SIZE * k)
    for i, t in enumerate(lines):
        c.drawString(*T(DET_X, DET_BASE + DET_PITCH * i), t)
    if show_checked:
        c.setFillColorRGB(0.45, 0.45, 0.45)
        c.setFont("Helvetica", 15 * k)
        c.drawCentredString(T(STAMP_W / 2, 0)[0], T(0, design_h - 16)[1],
                            f"Checked by ID Card Printer, {checked_on}")


def _draw_footer(c, x, y, sr, checked_on):
    """For invisible signatures: one honest status line at the bottom of page 1."""
    _draw_status_icon(c, sr.status, x + 5, y + 4, 5)
    c.setFillColorRGB(*STAMP_DARK[sr.status])
    c.setFont("Helvetica-Bold", 7)
    c.drawString(x + 14, y + 1.5, _latin(f"Digitally signed by {sr.signer or 'unknown signer'} - {STAMP_TEXT[sr.status]} "
                                         f"(checked by ID Card Printer, {checked_on})"))


def _res(o):
    return o.get_object() if hasattr(o, "get_object") else o


def _inherit(obj, key):
    for _ in range(12):
        if obj is None:
            return None
        if key in obj:
            return str(_res(obj[key]))
        obj = _res(obj.get("/Parent")) if "/Parent" in obj else None
    return None


def build_verified_copy(rep, out_path, password="", show_checked=False):
    """Write an unlocked copy of rep.path. The (now meaningless) digital-signature field is
    removed and replaced by a stamp showing the real result of the check, like a 'Print to PDF'
    copy. The original file is never touched."""
    import pypdf
    from pypdf.generic import ArrayObject, NameObject
    from reportlab.pdfgen import canvas as rlc

    reader = pypdf.PdfReader(rep.path)
    if reader.is_encrypted and int(reader.decrypt(password or "")) == 0:
        raise ValueError("The PDF could not be unlocked with that password.")
    writer = pypdf.PdfWriter(clone_from=reader)
    try:                                       # invisible provenance note in the file properties
        writer.add_metadata({"/Subject": f"Digital signature checked by ID Card Printer on "
                                         f"{datetime.datetime.now():%d %b %Y}: {rep.status}. "
                                         "This copy no longer contains the live signature."})
    except Exception:
        pass
    by_name = {s.field: s for s in rep.sigs}
    used, stamps, invisible = set(), {}, []
    checked_on = f"{datetime.datetime.now():%d %b %Y}"

    for pi, page in enumerate(writer.pages):
        annots = _res(page.get("/Annots"))
        if not annots:
            continue
        keep = []
        for ref in annots:
            a = _res(ref)
            if str(a.get("/Subtype")) == "/Widget" and _inherit(a, "/FT") == "/Sig":
                name = _inherit(a, "/T") or ""
                sr = by_name.get(name) or (rep.sigs[0] if len(rep.sigs) == 1 else None)
                try:
                    r = [float(v) for v in _res(a.get("/Rect"))]
                    rect = (min(r[0], r[2]), min(r[1], r[3]), max(r[0], r[2]), max(r[1], r[3]))
                except Exception:
                    rect = (0, 0, 0, 0)
                if sr is not None:
                    used.add(sr.field)
                    if rect[2] - rect[0] > 8 and rect[3] - rect[1] > 8:
                        stamps.setdefault(pi, []).append((rect, sr))
                    else:
                        invisible.append(sr)
                continue                                  # drop the signature widget
            keep.append(ref)
        page[NameObject("/Annots")] = ArrayObject(keep)

    invisible += [s for s in rep.sigs if s.field not in used]

    root = writer._root_object
    af = _res(root.get("/AcroForm")) if "/AcroForm" in root else None
    if af is not None:
        fields = _res(af.get("/Fields")) if "/Fields" in af else []
        af[NameObject("/Fields")] = ArrayObject(
            [f for f in (fields or []) if _inherit(_res(f), "/FT") != "/Sig"])
        if "/SigFlags" in af:
            del af["/SigFlags"]
    if "/Perms" in root:
        del root["/Perms"]

    for pi, page in enumerate(writer.pages):
        items = stamps.get(pi, [])
        extra = invisible if pi == 0 else []
        if not items and not extra:
            continue
        mb = page.mediabox
        buf = io.BytesIO()
        c = rlc.Canvas(buf, pagesize=(float(mb.right), float(mb.top)))
        for rect, sr in items:
            _draw_stamp(c, rect, sr, checked_on, show_checked)
        for k, sr in enumerate(extra):
            _draw_footer(c, float(mb.left) + 24, float(mb.bottom) + 14 + 14 * k, sr, checked_on)
        c.showPage()
        c.save()
        buf.seek(0)
        page.merge_page(pypdf.PdfReader(buf).pages[0])

    with open(out_path, "wb") as fh:
        writer.write(fh)
    return out_path


def status_icon(parent, status, size=44, bg=CARD_BG):
    """Round Adobe-style badge: green tick, yellow question mark, red cross."""
    col, glyph = SIG_STYLE.get(status, SIG_STYLE["none"])
    cv = tk.Canvas(parent, width=size, height=size, bg=bg, highlightthickness=0)
    cv.create_oval(2, 2, size - 2, size - 2, fill=col, outline="")
    cv.create_text(size / 2, size / 2 - 1, text=glyph, fill="white", font=(FONT, int(size * 0.5), "bold"))
    return cv


class TrustedCertsDialog(tk.Toplevel):
    """List and remove the certificates you chose to trust."""

    def __init__(self, app):
        super().__init__(app)
        self.app = app
        self.changed = False
        self.title("Trusted certificates")
        self.configure(bg=BG)
        self.transient(app)
        self.resizable(False, False)
        tk.Label(self, text="Certificates you trust for signature checking", bg=BG, fg=TEXT,
                 font=(FONT, 12, "bold")).pack(padx=18, pady=(16, 4), anchor="w")
        tk.Label(self, text="Windows' own trusted roots are always included. Remove an entry to stop trusting it.",
                 bg=BG, fg=MUTED, font=(FONT, 9)).pack(padx=18, anchor="w")
        self.lb = tk.Listbox(self, width=92, height=10, bg=CARD_BG, fg=TEXT, selectbackground=ACCENT,
                             selectforeground="white", bd=0, highlightthickness=0, font=(FONT, 10))
        self.lb.pack(padx=18, pady=12)
        bar = tk.Frame(self, bg=BG)
        bar.pack(fill="x", padx=18, pady=(0, 16))
        flat_button(bar, "Remove selected", self.remove, GHOST, DANGER).pack(side="left")
        flat_button(bar, "Close", self.close).pack(side="right")
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.paths = []
        self.fill()
        center_window(self)
        self.wait_visibility()
        self.grab_set()

    def fill(self):
        self.lb.delete(0, "end")
        self.paths = []
        items = load_user_trusted()
        for path, cert in items:
            self.paths.append(path)
            self.lb.insert("end", f"{cert_label(cert)}   —   SHA-256 {cert_fingerprint(cert)[:16]}…")
        if not items:
            self.lb.insert("end", "(nothing added yet)")

    def remove(self):
        sel = self.lb.curselection()
        if not sel or sel[0] >= len(self.paths):
            return
        try:
            os.remove(self.paths[sel[0]])
            self.changed = True
        except OSError as exc:
            messagebox.showerror("Could not remove", str(exc), parent=self)
        self.fill()

    def close(self):
        self.destroy()
        if self.changed:
            self.app.reverify_all()


class SignatureMixin:
    """Methods of the main window that belong to this feature."""


    # ------------------------------------------------- signature verification
    def load_pdfs(self, paths):
        pdfs = [p for p in paths if str(p).lower().endswith(".pdf")]
        if not pdfs:
            self.set_status("Please choose PDF files.")
            return
        self.config(cursor="watch")
        try:
            for n, path in enumerate(pdfs, 1):
                self.set_status(f"Verifying {os.path.basename(path)}  ({n}/{len(pdfs)}) …")
                rep = self.ask_unlock(self.verify(path))
                for i, old in enumerate(self.reports):
                    if os.path.abspath(old.path) == os.path.abspath(path):
                        self.reports[i] = rep
                        self.sel = i
                        break
                else:
                    self.reports.append(rep)
                    self.sel = len(self.reports) - 1
        finally:
            self.config(cursor="")
        self.update_all()
        rep = self.reports[self.sel]
        self.set_status(f"{rep.name}:  {rep.banner()[0]}")

    def verify(self, path):
        return verify_pdf(path, self.online_var.get(), self.passwords.get(os.path.abspath(path), ""))

    def ask_unlock(self, rep):
        """Ask for the password until the PDF opens or the user cancels."""
        while rep.needs_password:
            dlg = PasswordDialog(self, rep.name, "not correct" in rep.error)
            self.wait_window(dlg)
            if dlg.result is None:
                break
            self.passwords[os.path.abspath(rep.path)] = dlg.result
            self.config(cursor="watch")
            try:
                rep = self.verify(rep.path)
            finally:
                self.config(cursor="")
        return rep

    def unlock_report(self, rep):
        new = self.ask_unlock(rep)
        if rep in self.reports:
            self.reports[self.reports.index(rep)] = new
        self.update_all()
        self.set_status(f"{new.name}:  {new.banner()[0]}")

    def reverify_all(self):
        if not self.reports:
            return
        self.config(cursor="watch")
        self.set_status("Verifying again …")
        try:
            self.reports = [self.verify(r.path) for r in self.reports]
        finally:
            self.config(cursor="")
        self.update_all()
        self.set_status("All documents were verified again.")

    def trust_signer(self, sr):
        cert, root = sr.signer_cert, sr.root_cert
        info = (f"Signer:  {sr.signer}\nSHA-256:  {pretty_fp(sr.fingerprint)}\n\n"
                "Only continue if you know this signer and have checked the fingerprint with them.\n\n")
        if root is not None:
            ans = messagebox.askyesnocancel(
                "Trust this signer",
                info + "YES  =  trust only this signer's certificate\n"
                       f"NO  =  trust the authority \u201c{cert_label(root)}\u201d (everything it issued)\n"
                       "CANCEL  =  do nothing")
            if ans is None:
                return
            target = cert if ans else root
        else:
            if not messagebox.askyesno("Trust this signer", info + "Add this certificate to your trusted list?"):
                return
            target = cert
        try:
            trust_certificate(target)
        except Exception as exc:
            messagebox.showerror("Could not save", str(exc))
            return
        self.reverify_all()

    def install_sig_libs(self):
        """Install pyhanko (+ pypdf), then retry."""
        if not self.pip_install(["pyhanko", "pypdf"]):
            return
        if not HAS_SIG:
            messagebox.showerror("Installed, but it will not load",
                                 "pyhanko was installed but could not be loaded:\n" + SIG_IMPORT_ERROR +
                                 "\n\nClose and reopen the app, then try again.")
            return
        self.reverify_all()

    def manage_trust(self):
        self.wait_window(TrustedCertsDialog(self))

    def copy_text(self, text):
        self.clipboard_clear()
        self.clipboard_append(text)
        self.set_status("Copied to the clipboard.")

    def ensure_pypdf(self):
        if HAS_PYPDF:
            return True
        if messagebox.askyesno("One more package",
                               "Making an unlocked, printable copy needs the 'pypdf' package.\n\nInstall it now?"):
            return self.pip_install(["pypdf"]) and HAS_PYPDF
        return False

    def current_report(self):
        """The selected report, asking for the password first if the PDF is locked."""
        if not self.reports:
            messagebox.showinfo("Nothing selected", "Add a PDF first.")
            return None
        rep = self.reports[self.sel]
        if rep.needs_password:
            self.unlock_report(rep)
            rep = self.reports[self.sel]
        return rep

    def make_copy(self, rep, out_path):
        """Unlocked copy + truthful verification stamp (original is not modified)."""
        if not self.ensure_pypdf():
            return False
        self.config(cursor="watch")
        self.set_status("Creating the unlocked copy …")
        try:
            build_verified_copy(rep, out_path, self.passwords.get(os.path.abspath(rep.path), ""),
                               show_checked=self.checked_var.get())
        except Exception as exc:
            messagebox.showerror("Could not create the copy", f"{type(exc).__name__}: {exc}")
            self.set_status("Could not create the copy.")
            return False
        finally:
            self.config(cursor="")
        return True

    def open_selected_pdf(self):
        rep = self.current_report()
        if rep is None:
            return
        try:
            if rep.needs_password or rep.error or not (rep.sigs or rep.encrypted):
                open_file(rep.path)               # nothing to unlock or stamp: open the original
                return
            folder = os.path.join(tempfile.gettempdir(), "IDCardPrinter")
            os.makedirs(folder, exist_ok=True)
            out = os.path.join(folder, f"{os.path.splitext(rep.name)[0]}_verified_"
                                       f"{datetime.datetime.now():%H%M%S}.pdf")
            if self.make_copy(rep, out):
                open_file(out)
                self.set_status(f"Opened an unlocked copy  •  {rep.banner()[0]}")
        except Exception as exc:
            messagebox.showerror("Could not open", str(exc))

    def save_verified_copy(self):
        rep = self.current_report()
        if rep is None:
            return
        if rep.needs_password or rep.error:
            messagebox.showinfo("Cannot save yet", "Unlock the PDF first (🔑 Enter password).")
            return
        path = filedialog.asksaveasfilename(
            defaultextension=".pdf", filetypes=[("PDF", "*.pdf")],
            initialfile=os.path.splitext(rep.name)[0] + "_verified.pdf")
        if path and self.make_copy(rep, path):
            self.set_status(f"Saved unlocked copy: {path}")

    def save_report(self):
        if not self.reports:
            messagebox.showinfo("Nothing to save", "Add a PDF first.")
            return
        rep = self.reports[self.sel]
        path = filedialog.asksaveasfilename(
            defaultextension=".txt", filetypes=[("Text file", "*.txt")],
            initialfile=os.path.splitext(rep.name)[0] + "_signature_report.txt")
        if path:
            try:
                with open(path, "w", encoding="utf-8") as fh:
                    fh.write(report_text(rep))
                self.set_status(f"Report saved: {path}")
            except Exception as exc:
                messagebox.showerror("Could not save", str(exc))

    def fill_sig_list(self):
        if not self.reports:
            self.empty_hint("No documents yet.\nPaste or add a signed PDF to verify it.")
            return
        small = lambda parent, text, cmd, hov=GHOST_H: flat_button(
            parent, text, cmd, GHOST, hov, size=9, padx=7, pady=2)
        for n, rep in enumerate(self.reports):
            on = n == self.sel
            row = tk.Frame(self.linner, bg=CARD_BG, highlightthickness=2 if on else 1,
                           highlightbackground=ACCENT if on else BORDER)
            row.pack(fill="x", padx=6, pady=4)
            ic = status_icon(row, rep.status, 42, CARD_BG)
            ic.grid(row=0, column=0, rowspan=3, padx=12, pady=10)
            t1 = tk.Label(row, text=rep.name, bg=CARD_BG, fg=TEXT, font=(FONT, 10, "bold"),
                          anchor="w", justify="left", wraplength=250)
            t1.grid(row=0, column=1, sticky="sw", pady=(10, 0))
            t2 = tk.Label(row, text=rep.banner()[1], bg=CARD_BG, fg=SIG_STYLE[rep.status][0],
                          font=(FONT, 9), anchor="w", justify="left", wraplength=250)
            t2.grid(row=1, column=1, sticky="nw")
            for w_ in (row, ic, t1, t2):
                w_.bind("<Button-1>", lambda e, k=n: self.select(k))
            bar = tk.Frame(row, bg=CARD_BG)
            bar.grid(row=2, column=1, sticky="nw", pady=(4, 8))
            small(bar, "▲", lambda i=rep: self.move(i, -1)).pack(side="left", padx=(0, 4))
            small(bar, "▼", lambda i=rep: self.move(i, 1)).pack(side="left", padx=(0, 4))
            small(bar, "✕", lambda i=rep: self.remove(i), DANGER).pack(side="left")

    def refresh_sig_panel(self):
        for w in self.sig_head.winfo_children():
            w.destroy()
        for w in self.sig_inner.winfo_children():
            w.destroy()
        self.sig_cv.yview_moveto(0)
        if not self.reports:
            tk.Label(self.sig_inner, bg=PANEL, fg=MUTED, font=(FONT, 11), justify="center", pady=60,
                     text="Add a signed PDF to check its signatures.\n\n"
                          "✔  green  =  genuine, and the signer is trusted\n"
                          "?  yellow  =  genuine, but you have not trusted the signer yet\n"
                          "✖  red  =  altered after signing, or invalid").pack(fill="x")
            return
        rep = self.reports[self.sel]
        title, sub = rep.banner()
        col = SIG_STYLE[rep.status][0]

        bar = tk.Frame(self.sig_head, bg=CARD_BG, highlightthickness=1, highlightbackground=col)
        bar.pack(fill="x")
        status_icon(bar, rep.status, 64, CARD_BG).pack(side="left", padx=16, pady=14)
        txt = tk.Frame(bar, bg=CARD_BG)
        txt.pack(side="left", fill="x", expand=True)
        tk.Label(txt, text=title, bg=CARD_BG, fg=TEXT, font=(FONT, 13, "bold"),
                 wraplength=420, justify="left", anchor="w").pack(anchor="w")
        tk.Label(txt, text=sub, bg=CARD_BG, fg=col, font=(FONT, 10), wraplength=420,
                 justify="left", anchor="w").pack(anchor="w", pady=(2, 0))
        tk.Label(txt, text=rep.name, bg=CARD_BG, fg=MUTED, font=(FONT, 9), anchor="w").pack(anchor="w")
        if rep.needs_password:
            flat_button(bar, "🔑  Enter password", lambda r=rep: self.unlock_report(r), ACCENT, ACCENT_H,
                        size=9, padx=10, pady=4).pack(side="right", padx=14)
        elif rep.needs_install:
            flat_button(bar, "⬇  Install pyhanko now", self.install_sig_libs, ACCENT, ACCENT_H,
                        size=9, padx=10, pady=4).pack(side="right", padx=14)
        else:
            flat_button(bar, "↻  Verify again", self.reverify_all, GHOST, GHOST_H,
                        size=9, padx=10, pady=4).pack(side="right", padx=14)

        for i, sr in enumerate(rep.sigs, 1):
            scol = SIG_STYLE[sr.status][0]
            card = tk.Frame(self.sig_inner, bg=CARD_BG, highlightthickness=1, highlightbackground=BORDER)
            card.pack(fill="x", pady=(0, 10), padx=(0, 6))
            top = tk.Frame(card, bg=CARD_BG)
            top.pack(fill="x", padx=14, pady=(12, 6))
            status_icon(top, sr.status, 36, CARD_BG).pack(side="left")
            t = tk.Frame(top, bg=CARD_BG)
            t.pack(side="left", padx=12, fill="x", expand=True)
            tk.Label(t, text=f"Signature {i}" + (f"   •   {sr.field}" if sr.field else ""), bg=CARD_BG,
                     fg=TEXT, font=(FONT, 11, "bold"), anchor="w").pack(anchor="w")
            tk.Label(t, text=sr.headline, bg=CARD_BG, fg=scol, font=(FONT, 10, "bold"),
                     wraplength=440, justify="left", anchor="w").pack(anchor="w")
            for note in sr.notes:
                tk.Label(card, text="•  " + note, bg=CARD_BG, fg=MUTED, font=(FONT, 9),
                         wraplength=520, justify="left", anchor="w").pack(anchor="w", padx=16)
            grid = tk.Frame(card, bg=CARD_BG)
            grid.pack(fill="x", padx=16, pady=(8, 6))
            for r_, (k, v) in enumerate(sr.rows()):
                tk.Label(grid, text=k, bg=CARD_BG, fg=MUTED, font=(FONT, 9), width=16,
                         anchor="w").grid(row=r_, column=0, sticky="nw", pady=1)
                tk.Label(grid, text=v, bg=CARD_BG, fg=TEXT, font=(FONT, 9), wraplength=400,
                         justify="left", anchor="w").grid(row=r_, column=1, sticky="w", pady=1)
            btns = tk.Frame(card, bg=CARD_BG)
            btns.pack(fill="x", padx=16, pady=(2, 12))
            if sr.status == "unknown" and sr.signer_cert is not None:
                flat_button(btns, "✔  Trust this signer", lambda x=sr: self.trust_signer(x),
                            ACCENT, ACCENT_H, size=9, padx=10, pady=4).pack(side="left", padx=(0, 8))
            if sr.fingerprint:
                flat_button(btns, "Copy fingerprint", lambda x=sr: self.copy_text(pretty_fp(x.fingerprint)),
                            GHOST, GHOST_H, size=9, padx=10, pady=4).pack(side="left")
