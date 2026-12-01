"""Penyimpanan penilaian. Dua pilihan, antarmuka fungsinya sama:

  - SQLite (berkas penilaian.db): bawaan. Cocok kalau aplikasi dijalankan di laptop sendiri.
  - Supabase (REST/PostgREST): permanen. Cocok untuk aplikasi yang di-deploy (Streamlit Cloud, dll).
    Diaktifkan dengan atur_supabase(url, kunci); tabelnya dibuat dulu lewat supabase_skema.sql.
"""
import json
import sqlite3
import time
from contextlib import closing
from datetime import datetime, timezone

DB_PATH = "penilaian.db"
_SB = None                     

SKEMA = """
CREATE TABLE IF NOT EXISTS sesi (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    rater TEXT NOT NULL,
    prodi TEXT,
    query_id TEXT NOT NULL,
    query_judul TEXT,
    k INTEGER NOT NULL,
    susunan TEXT NOT NULL,
    daftar TEXT NOT NULL,
    pilihan_terbaik TEXT,
    waktu TEXT NOT NULL,
    UNIQUE (rater, query_id)
);
CREATE TABLE IF NOT EXISTS nilai (
    rater TEXT NOT NULL,
    query_id TEXT NOT NULL,
    buku_id TEXT NOT NULL,
    nilai INTEGER NOT NULL CHECK (nilai BETWEEN 1 AND 5),
    waktu TEXT NOT NULL,
    PRIMARY KEY (rater, query_id, buku_id)
);
"""


def atur_supabase(url, kunci):
    global _SB
    header = {"apikey": kunci, "Content-Type": "application/json"}
    if kunci.startswith("eyJ"):
        header["Authorization"] = f"Bearer {kunci}"
    _SB = {"url": url.rstrip("/") + "/rest/v1", "header": header}


def nama_backend():
    return "Supabase" if _SB else "SQLite"


def _sekarang():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _koneksi():
    con = sqlite3.connect(DB_PATH, timeout=15)
    con.row_factory = sqlite3.Row
    return con


def _rest(metode, tabel, params=None, isi=None, prefer=None, ulang=3):
    """Satu permintaan ke Supabase. Gangguan jaringan dan galat 5xx dicoba ulang; galat 4xx langsung gagal."""
    import requests
    header = dict(_SB["header"])
    if prefer:
        header["Prefer"] = prefer
    terakhir = None
    for i in range(ulang):
        try:
            r = requests.request(metode, f"{_SB['url']}/{tabel}", params=params, json=isi,
                                 headers=header, timeout=15)
            if r.status_code < 400:
                return r
            if r.status_code < 500:
                raise RuntimeError(f"Supabase {r.status_code}: {r.text[:200]}")
            terakhir = RuntimeError(f"Supabase {r.status_code}: {r.text[:200]}")
        except requests.RequestException as e:
            terakhir = e
        time.sleep(0.5 * (i + 1))
    raise terakhir


def siapkan():
    if _SB:
        return
    with closing(_koneksi()) as con:
        con.execute("PRAGMA journal_mode=WAL")
        con.executescript(SKEMA)
        con.commit()


def _ke_sesi(row):
    if row is None:
        return None
    d = dict(row)
    for kolom in ("susunan", "daftar"):
        if isinstance(d[kolom], str):
            d[kolom] = json.loads(d[kolom])
    return d


def ambil_sesi(rater, query_id):
    if _SB:
        r = _rest("GET", "sesi", params={"rater": f"eq.{rater}", "query_id": f"eq.{query_id}", "select": "*"})
        baris = r.json()
        return _ke_sesi(baris[0]) if baris else None
    with closing(_koneksi()) as con:
        row = con.execute("SELECT * FROM sesi WHERE rater=? AND query_id=?", (rater, query_id)).fetchone()
    return _ke_sesi(row)


def buat_sesi(rater, prodi, query_id, query_judul, k, susunan, daftar):
    if _SB:
        _rest("POST", "sesi", params={"on_conflict": "rater,query_id"},
              isi={"rater": rater, "prodi": prodi, "query_id": query_id, "query_judul": query_judul, "k": k,
                   "susunan": susunan, "daftar": daftar, "waktu": _sekarang()},
              prefer="resolution=ignore-duplicates,return=minimal")
        return ambil_sesi(rater, query_id)
    with closing(_koneksi()) as con, con:
        con.execute(
            "INSERT OR IGNORE INTO sesi (rater, prodi, query_id, query_judul, k, susunan, daftar, waktu) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (rater, prodi, query_id, query_judul, k, json.dumps(susunan), json.dumps(daftar), _sekarang()),
        )
    return ambil_sesi(rater, query_id)


def simpan_nilai(rater, query_id, buku_id, nilai):
    if _SB:
        _rest("POST", "nilai", params={"on_conflict": "rater,query_id,buku_id"},
              isi={"rater": rater, "query_id": query_id, "buku_id": buku_id, "nilai": int(nilai),
                   "waktu": _sekarang()},
              prefer="resolution=merge-duplicates,return=minimal")
        return
    with closing(_koneksi()) as con, con:
        con.execute(
            "INSERT INTO nilai (rater, query_id, buku_id, nilai, waktu) VALUES (?,?,?,?,?) "
            "ON CONFLICT(rater, query_id, buku_id) DO UPDATE SET nilai=excluded.nilai, waktu=excluded.waktu",
            (rater, query_id, buku_id, int(nilai), _sekarang()),
        )


def ambil_nilai(rater, query_id):
    if _SB:
        r = _rest("GET", "nilai", params={"rater": f"eq.{rater}", "query_id": f"eq.{query_id}",
                                          "select": "buku_id,nilai"})
        return {b["buku_id"]: b["nilai"] for b in r.json()}
    with closing(_koneksi()) as con:
        rows = con.execute("SELECT buku_id, nilai FROM nilai WHERE rater=? AND query_id=?",
                           (rater, query_id)).fetchall()
    return {r["buku_id"]: r["nilai"] for r in rows}


def simpan_pilihan(rater, query_id, sistem):
    if _SB:
        _rest("PATCH", "sesi", params={"rater": f"eq.{rater}", "query_id": f"eq.{query_id}"},
              isi={"pilihan_terbaik": sistem}, prefer="return=minimal")
        return
    with closing(_koneksi()) as con, con:
        con.execute("UPDATE sesi SET pilihan_terbaik=? WHERE rater=? AND query_id=?", (sistem, rater, query_id))


def tabel(nama):
    """Seluruh isi tabel 'sesi' atau 'nilai' sebagai DataFrame. Kolom JSON dikembalikan sebagai teks JSON."""
    import pandas as pd
    assert nama in ("sesi", "nilai")
    if _SB:
        urut = "id.asc" if nama == "sesi" else "rater.asc,query_id.asc,buku_id.asc"
        baris, awal, ukuran = [], 0, 1000
        while True:
            bagian = _rest("GET", nama, params={"select": "*", "order": urut,
                                                "limit": ukuran, "offset": awal}).json()
            baris += bagian
            if len(bagian) < ukuran:
                break
            awal += ukuran
        df = pd.DataFrame(baris)
        for kolom in ("susunan", "daftar"):
            if kolom in df.columns:
                df[kolom] = df[kolom].map(json.dumps)
        return df
    with closing(_koneksi()) as con:
        return pd.read_sql_query(f"SELECT * FROM {nama}", con)


def salinan_db():
    """Salinan utuh database SQLite sebagai bytes (memakai API backup, jadi isi berkas -wal ikut tersalin)."""
    import os
    import tempfile
    if _SB:
        raise RuntimeError("Salinan .db hanya untuk SQLite. Untuk Supabase, unduh CSV.")
    with tempfile.TemporaryDirectory() as folder:
        tujuan = os.path.join(folder, "salinan.db")
        with closing(_koneksi()) as sumber, closing(sqlite3.connect(tujuan)) as salin:
            sumber.backup(salin)
        with open(tujuan, "rb") as fh:
            return fh.read()


def tes_koneksi():
    """Mengembalikan (berhasil, pesan). Pada Supabase: baca, tulis, baca ulang, lalu hapus satu baris percobaan."""
    try:
        if not _SB:
            with closing(_koneksi()) as con:
                con.execute("SELECT 1")
            return True, "SQLite: berkas database bisa dibuka."
        _rest("GET", "sesi", params={"select": "id", "limit": 1})
        _rest("GET", "nilai", params={"select": "rater", "limit": 1})
        _rest("POST", "nilai", params={"on_conflict": "rater,query_id,buku_id"},
              isi={"rater": "__tes__", "query_id": "__tes__", "buku_id": "__tes__", "nilai": 3,
                   "waktu": _sekarang()},
              prefer="resolution=merge-duplicates,return=minimal")
        baca = _rest("GET", "nilai", params={"rater": "eq.__tes__", "select": "nilai"}).json()
        _rest("DELETE", "nilai", params={"rater": "eq.__tes__"}, prefer="return=minimal")
        if not baca or baca[0]["nilai"] != 3:
            raise RuntimeError("data percobaan tidak terbaca kembali")
        return True, "Supabase: baca, tulis, dan hapus berhasil."
    except Exception as e:
        return False, f"Gagal: {e}"