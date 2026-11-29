# Novel Translator — Inggris → Indonesia

Penerjemah novel (light novel / web novel) yang menjaga konsistensi istilah, memori
cerita tanpa spoiler, dan kualitas keluaran lewat pemeriksaan otomatis. Hasil akhirnya
EPUB utuh, bukan tumpukan teks.

Status: **berfungsi**. Uji nyata pada *Overlord* vol. 1 (Yen Press): Prolog + Bab 1
terjemahan penuh 490/490 paragraf, 0 gagal, EPUB hasil lolos validasi (58 entri,
XHTML valid, penanda halaman utuh). Biaya uji itu $0,0413 (≈ Rp681) termasuk ekstraksi
memori dan ringkasan. Perkiraan sisa vol. 1 (2.045 paragraf): ±$0,11.

---

## 1. Pasang & jalankan

```bash
# dependensi (sudah terpasang di .venv ini)
.venv/Scripts/pip install openai lxml pyyaml

# 1) daftarkan EPUB
.venv/Scripts/python -m novel_tr ingest --series Overlord "input/Overlord/Overlord v01 ....epub"

# 2) lihat perkiraan biaya dulu
.venv/Scripts/python -m novel_tr translate --series Overlord --book v01 --dry-run

# 3) terjemahkan (bisa dihentikan kapan saja, jalankan lagi untuk melanjutkan)
.venv/Scripts/python -m novel_tr translate --series Overlord --book v01

# 4) cek progres
.venv/Scripts/python -m novel_tr status --series Overlord
```

Hasil ada di `output/<Seri>/<volume>/`:

| Berkas | Isi |
|---|---|
| `*.epub` | EPUB terjemahan (judul, TOC, gambar, stylesheet asli dipertahankan) |
| `review.md` | ringkasan per bab + paragraf yang gagal + usulan istilah + biaya |
| `text/*.xhtml` | XHTML hasil, untuk diperiksa tanpa membongkar EPUB |

---

## 2. Perintah

| Perintah | Fungsi |
|---|---|
| `init --series S` | buat `series/S/{style,characters,glossary}.yaml` |
| `ingest --series S PATH... [--volume N]` | baca EPUB (zip atau folder hasil ekstrak) → SQLite |
| `translate --series S [--book v01] [--chapters 1-3] [--dry-run] [--limit N] [--force] [--retry-failed] [--no-knowledge] [--no-export]` | terjemahkan |
| `export --series S [--book v01]` | bangun ulang EPUB dari hasil tersimpan (tanpa panggilan API) |
| `status --series S` | progres per volume |
| `knowledge --series S [--upto N]` | isi memori cerita, dilihat dari batas bab N |
| `glossary list\|merge\|check --series S` | lihat / gabungkan usulan / cek konflik istilah |
| `profiles sync\|list\|show --series S` | profil gaya bicara tokoh |
| `inspect PATH` | lihat dokumen dan jumlah karakter di dalam EPUB |

---

## 3. Cara kerja (dan di mana fiturnya)

```
EPUB → ingest → SQLite ─┬─ memori cerita (ekstraksi 1×/bab, berbatas bab)
                        ├─ potongan ±3.500 karakter → prompt → model → JSON paragraf
                        ├─ QC per paragraf → gagal? ulang dengan umpan balik
                        └─ simpan per paragraf → ekspor EPUB + review.md
```

1. **Terjemahan EN→ID yang luwes.** Narasi dan dialog punya aturan register terpisah di
   `style.yaml`; efek suara dan idiom diterjemahkan maknanya (`novel_tr/prompts.py`).
2. **Memori konteks tanpa spoiler.** Setiap fakta disimpan di tabel `knowledge` dengan
   `chapter_order` dan `chapter_label`. Saat menerjemahkan bab N, hanya fakta dengan
   `chapter_order ≤ N` yang disuntikkan. Fakta yang berubah tidak ditimpa: fakta lama
   ditutup lewat `valid_to`, jadi "A sekutu" (bab 5) tetap berlaku sampai bab 40, dan
   "A pengkhianat" baru terlihat sejak bab 40 (`novel_tr/knowledge.py`, `db.py`).
3. **Glosarium terkunci.** `series/Overlord/glossary.yaml`: `id` = terjemahan baku yang
   selalu disuntikkan; `aliases` = ejaan varian yang menunjuk terjemahan yang sama;
   `locked: false` = saran saja; `reveal_chapter` = istilah disembunyikan sebelum bab itu.
4. **Profil gaya bicara.** `characters.yaml`: `first_person` (aku/gue/saya),
   `second_person` (kamu/lu/Anda), `politeness`, `voice`. Hanya tokoh yang muncul di
   potongan teks yang disuntikkan. `profiles sync` menambahkan tokoh baru sebagai
   kerangka kosong untuk Anda isi.
5. **Konteks antar-paragraf.** Tiap permintaan membawa 2 paragraf sebelumnya (versi
   Indonesia yang sudah jadi), ringkasan 3 bab terakhir, dan ringkasan berjalan seri.
6. **Pemeriksaan otomatis** (`novel_tr/qc.py`): jumlah paragraf, tag inline utuh,
   istilah glosarium dipakai, panjang wajar (0,55–2,0× sumber), tidak ada sisa kalimat
   Inggris, tanda kutip dialog, dan istilah yang bocor sebelum waktunya. Gagal → diulang
   (maks `QC_RETRIES`) dengan umpan balik spesifik; tetap gagal → paragraf dibiarkan
   bahasa Inggris dan dicatat di `review.md`.
7. **Hemat & bisa dilanjutkan.** Tiap paragraf disimpan dengan kunci cache sendiri
   (`src_text + hash gaya seri + istilah glosarium yang muncul di paragraf itu +
   susunan potongan`). Menghentikan proses (Ctrl+C, jaringan putus) tidak membuang
   biaya: perintah yang sama hanya mengerjakan paragraf yang belum ada atau yang
   kuncinya berubah — memperbaiki satu istilah mengulang potongan yang memuat istilah
   itu saja, bukan seluruh buku. `--dry-run` menyusun prompt sungguhan lalu menghitung
   token dan biaya tanpa memanggil API.
8. **Koreksi manual berlaku seterusnya.** Edit `glossary.yaml` → `prompt_hash` berubah →
   bab berikutnya (dan bab lama bila dijalankan ulang) memakai istilah baru.
9. **Style guide per seri.** `series/<Seri>/style.yaml`: register narasi/dialog/monolog,
   kebijakan honorifik (`keep`/`localize`/`mixed` + peta `san→Kak`), aturan angka/idiom,
   `extra_instructions`, dan anggaran token konteks.
10. **Struktur EPUB apa adanya.** Ingest memakai `content.opf` + spine + `toc.ncx`;
    penomoran bab dibaca dari `<h1>` di dalam dokumen (bukan nama file), karena di
    Overlord `chapter001.xhtml` hanya halaman gambar. Tag inline (`<em>`, `<span>`,
    `<img>`, `<a href>`) dan penanda halaman `page-NNN` dipertahankan; TOC dan
    `dc:title` ikut diperbarui.
11. **Hemat token.** Potongan digabung sampai ±3.500 karakter (bukan satu permintaan per
    paragraf), glosarium dan fakta disaring berdasarkan istilah/tokoh yang benar-benar
    muncul, dan konteks dibatasi jumlah baris lewat `style.yaml → tokens`.

---

## 4. Berkas konfigurasi (boleh diedit kapan saja)

```
series/Overlord/glossary.yaml    istilah + alias + reveal_chapter
series/Overlord/characters.yaml  profil suara per tokoh
series/Overlord/style.yaml       register, honorifik, aturan, anggaran token
.env                             API key, model, ukuran potongan, tarif
```

Variabel `.env` yang dikenal: `GRIPHUB_API_KEY`, `GRIPHUB_BASE_URL`, `GRIPHUB_MODEL`
(default semua peran), `MODEL_TRANSLATE`, `MODEL_KNOWLEDGE`, `MODEL_SUMMARY`,
`CHUNK_CHARS`, `QC_RETRIES`, `TRANSLATE_TEMPERATURE`, `REQUEST_TIMEOUT`,
`PRICE_INPUT_PER_MTOK`, `PRICE_OUTPUT_PER_MTOK`, `USD_TO_IDR`.

Tarif bawaan hanya **asumsi** untuk estimasi; ganti dengan tarif router Anda.

---

## 5. Skrip bantu

| Skrip | Kapan dipakai |
|---|---|
| `scripts/backfill_anchors.py --series S` | mengisi kolom penanda halaman untuk basis data yang dibuat sebelum fitur itu ada |
| `scripts/rehash.py --series S` | menghitung ulang kunci cache tanpa memanggil API saat aturan kunci berubah |

## 6. Uji

```bash
.venv/Scripts/python -m unittest discover -s tests -v
```

21 uji tanpa jaringan: pemotongan, alias glosarium, aturan QC, batas spoiler
(fakta bab 5 vs 40), dan tulis-ulang XHTML (tag + penanda halaman).

---

## 7. Batasan yang diketahui

- Hanya Inggris → Indonesia. Adaptor Jepang (segmentasi kalimat, honorifik asli,
  ruby) belum ada; `docs/` di folder ini memuat rancangannya.
- Ekstraksi memori memakai satu panggilan model per bab dan membaca bab itu sendiri,
  jadi fakta yang muncul di tengah bab ikut terlihat saat menerjemahkan bab tersebut
  (batas `≤ N` sesuai spesifikasi, bukan `≤ N−1`). Bisa diubah di
  `novel_tr/knowledge.py` bila ingin lebih ketat.
- Pelacakan posisi adegan belum ada; konteks memakai paragraf + ringkasan bab.
- `knowledge list` menampilkan fakta apa adanya — pemeriksaan silang antar fakta
  (kontradiksi halus) belum otomatis.
