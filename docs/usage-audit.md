# Audit pemakaian kredit vs token tercatat

Tanggal audit: 2026-11-20 · repo `Novel_Translator` · router `http://localhost:20128/v1`
(griphub, model `griphub/deepseek-v4.1-flash`)

## Ringkasan

1. **Hanya ada satu titik panggilan API di kode produksi**: `novel_tr/llm.py` →
   `client.chat.completions.create`. Tidak ada `requests`/`httpx`/`urllib` lain, tidak ada
   `messages.create`, tidak ada panggilan ganda untuk satu tugas.
2. Retry SDK sudah dimatikan (`max_retries=0`), tetapi retry manual melakukan **4 percobaan**
   dan hanya percobaan yang berhasil yang dicatat. Percobaan 2–4 tidak meninggalkan jejak
   apa pun — termasuk bila router sudah menghasilkan (dan menagih) keluaran sebelum klien
   kehabisan waktu.
3. **Streaming tidak dipakai sama sekali**, jadi hipotesis "streaming tanpa usage" tidak
   berlaku. (Sekarang sudah didukung + `stream_options={"include_usage": True}`.)
4. History percakapan tidak dibangun ulang; setiap panggilan stateless (`system` + `user`).
   Konteks tambahan (fakta, ringkasan, digest, paragraf sebelumnya) berbatas lewat
   `style.tokens`, dan sekarang punya batas token keras (`MAX_PROMPT_TOKENS`).
5. Pembacaan usage lama hanya memakai `prompt_tokens` + `completion_tokens`; `total_tokens`,
   `cached_tokens`, `reasoning_tokens`, `cache_write_tokens` diabaikan, dan fallback estimasi
   hanya jalan kalau `prompt_tokens == 0` — tanpa penanda `estimated`.
6. **Bukti terukur: router menambahkan ±2.000 token tetap pada setiap permintaan.**
   Permintaan berisi `"Say OK."` dilaporkan `prompt_tokens: 2007`. Ini bukan berasal dari
   kode aplikasi (lihat §Bukti empiris).

Poin 6 + F9 menjelaskan kenapa kredit terasa jauh lebih besar daripada teks yang Anda kirim:
biaya sebenarnya dikendalikan **jumlah permintaan**, bukan jumlah karakter novel. Riwayat
DB berisi 2.390 panggilan; dengan overhead ±2.000 token, itu sekitar **4,8 juta token
(~39%) dari 12,4 juta token masuk yang tercatat** hanya untuk awalan yang disisipkan router.

---

## Titik panggilan API

| # | Lokasi | Fungsi | Stream | Retry | Loop | History | Cara usage dibaca | Hipotesis terkait |
|---|--------|--------|--------|-------|------|---------|-------------------|-------------------|
| 1 | `novel_tr/llm.py:56` (sebelum perubahan) | `Llm.chat` → `chat.completions.create` | tidak | SDK 0; manual `range(4)` tanpa log per percobaan | dipanggil per potongan | tidak ada (stateless) | `prompt_tokens` + `completion_tokens` saja | 1, 5, 6 |
| 2 | `novel_tr/knowledge.py:76` | ekstraksi fakta (teks bab penuh, maks 14.000 karakter) | tidak | via #1 | 1× per bab | tidak | via #1 | 2, 4 |
| 3 | `novel_tr/knowledge.py:126` | ringkasan bab (teks bab penuh lagi) | tidak | via #1 | 1× per bab | tidak | via #1 | 2, 4 |
| 4 | `novel_tr/knowledge.py:142` | ringkasan berjalan (digest) | tidak | via #1 | tiap 5 bab | tidak | via #1 | 4 |
| 5 | `novel_tr/pipeline.py:299` dan `:330` | terjemahan per potongan + ulang QC | tidak | via #1 | per potongan; ulang per paragraf gagal | konteks disusun ulang tiap potongan | via #1 | 1, 2 |
| 6 | `scripts/retranslate_pronouns.py:137` | mode edit pronomina | tidak | via #1 | **1 panggilan per paragraf** | 2 paragraf konteks | via #1 | 2, 4 |

Tidak ditemukan: `requests.post`, `httpx.*`, `urllib`, `litellm`, `anthropic`, panggilan
ganda untuk tugas yang sama, atau loop yang tidak perlu di jalur produksi.

---

## Temuan

**F1 — Retry manual tidak terlihat (risiko tinggi, hipotesis 1).**
`llm.py` lama: `for attempt in range(4)` dengan `time.sleep(2 ** attempt * 2)`; hanya
percobaan sukses yang memanggil `db.log_usage`. `request_timeout` 180 detik dan
`max_tokens` besar berarti wajar bila generasi panjang melewati timeout di klien padahal
router sudah menyelesaikan (dan menagih) generasi itu. Setiap kejadian seperti itu
menghasilkan kredit terpotong **tanpa** baris log. Tidak ada cara membuktikannya dari DB
lama, karena kegagalan memang tidak pernah dicatat.

**F2 — Overhead ±2.000 token per permintaan dari router (risiko tinggi, di luar kode).**
Terukur langsung (§Bukti empiris). Konsekuensi: setiap panggilan tambahan — termasuk
percobaan ulang QC dan mode edit per paragraf — membawa biaya tetap ±2.000 token.
Ini menyentuh hipotesis 4 (konteks membengkak) tetapi sumbernya bukan riwayat percakapan,
melainkan awalan tetap di sisi router.

**F3 — Usage dibaca tidak lengkap (risiko sedang, hipotesis 5 & 6).**
Kode lama mengabaikan `total_tokens`, `prompt_tokens_details.cached_tokens`,
`completion_tokens_details.reasoning_tokens`, dan `cache_write_tokens`. Bila router
melaporkan `total_tokens` lebih besar daripada `prompt_tokens + completion_tokens`, atau
melaporkan reasoning di luar `completion_tokens`, angka lokal lebih kecil daripada tagihan.
Sekarang: `total_tokens` dipakai sebagai dasar, reasoning ditambahkan hanya bila terbukti
belum termasuk (agar tidak dobel), cache dihitung dengan tarif terpisah bila diisi.

**F4 — Estimasi lokal tidak ditandai (risiko sedang, hipotesis 3 & 6).**
Fallback lama hanya aktif bila `prompt_tokens == 0`, dan hasilnya dicampur ke total tanpa
penanda. Bila router mengirim `prompt_tokens` tetapi `completion_tokens = 0` (mis. usage
terpotong), tidak ada fallback sama sekali. Sekarang setiap baris log punya `estimated`,
`usage_reported`, dan `notes`.

**F5 — Ekstraksi memori + ringkasan bab mengirim teks bab penuh dua kali (risiko sedang,
hipotesis 2).** Satu bab = 1 panggilan ekstraksi (maks 14.000 karakter) + 1 panggilan
ringkasan (14.000 karakter lagi) + N panggilan terjemahan. Selain itu `build_knowledge`
melewati bab hanya bila sudah ada baris `knowledge`; bab yang mengekstrak 0 fakta akan
diproses ulang (dan ditagih) setiap kali `translate` dijalankan. Tidak diubah karena
menyentuh logika bisnis — dicatat sebagai rekomendasi.

**F6 — Percobaan ulang QC mengirim ulang potongan (risiko rendah, hipotesis 2).**
DB: 2.367 paragraf tersimpan dengan `attempts=2`, 147 dengan `attempts=3`. Ini bukan
panggilan ganda yang salah — memang alur perbaikan — tetapi setiap ulang = 1 permintaan
baru + overhead router.

**F7 — Mode edit pronomina = 1 permintaan per paragraf (risiko rendah).**
`scripts/retranslate_pronouns.py --mode edit` memanggil model per paragraf sasaran.
Untuk 100 paragraf itu 100 permintaan, masing-masing ±2.000 token overhead.

**F9 — Pada streaming, router melaporkan `prompt_tokens` TANPA awalan ±2.000 token itu
(risiko tinggi, hipotesis 3 & 6).** Prompt yang sama diukur dua kali: non-streaming
`prompt_tokens = 2050`, streaming `prompt_tokens = 50`, selisih tepat 2.000. Pola ini hanya
muncul bila jawaban model lebih dari 2 token; untuk jawaban 1–2 token kedua jalur sama-sama
melaporkan 2.012. Artinya angka `usage` dari jalur streaming tidak bisa dipakai untuk
rekonsiliasi kredit, dan bila produksi memakai streaming, log lokal akan **kurang catat
±2.000 token per permintaan**.

Deteksi otomatis dari sisi klien tidak mungkin: 50 token masih wajar untuk prompt 200
karakter, jadi tidak ada ambang yang bisa membedakan "tanpa awalan" dari "prompt kecil".
Karena itu penanganannya bukan filter, melainkan: `LLM_STREAM` dibiarkan mati secara default,
dan setiap baris log mencatat `stream` + `stream_include_usage` supaya pola ini kelihatan
saat data dibandingkan dengan dashboard.

**F8 — Router tidak memberi `x-request-id` dan selalu melaporkan `cached_tokens: 0`
(informasi).** Korelasi request↔tagihan tidak mungkin dari sisi klien tanpa ID; karena itu
log sekarang membuat `call_id` sendiri per panggilan logis. Cache prompt tidak pernah
terlihat terpakai — bila router menagih cache-write secara terpisah, itu tidak akan muncul
di `usage` sama sekali.

---

## Bukti empiris (probe langsung ke router, 2026-11-20)

| Permintaan | `prompt_tokens` | `completion_tokens` | Perkiraan lokal isi prompt | Selisih |
|---|---|---|---|---|
| `"Say OK."` | 2.007 | 1 | ~5 token | **+2.002** |
| `"Say OK."` + filler ~540 token | 2.608 | 1 | ~540 token | **+2.068** |
| `"Say OK."` (ulang, identik) | 2.007 | 1 | ~5 token | +2.002 |
| `test_usage.py` kasus 1 (system+kalimat) | 2.050 | 33 | 55 | +1.995 |
| `test_usage.py` kasus 3 (history + tools) | 2.377 | 34 | 173 | +2.204 |

Matriks jalur streaming vs non-streaming (prompt identik, diulang 3× dan hasilnya stabil):

| system | user | non-stream | stream |
|---|---|---|---|
| pendek | `"Say OK"` | 2.012 | 2.012 |
| panjang | kalimat novel | 2.047 | **47** |
| panjang | `"Say OK"` | 2.024 | 2.024 |
| pendek | kalimat novel | 2.035 | **35** |

Selisih selalu tepat 2.000 dan hanya hilang di jalur streaming ketika model menjawab lebih
dari ~2 token.

Router juga memakai lebih dari satu jalur upstream — terbaca dari `response_model` di log:
`deepseek-ai/DeepSeek-V4.1-Flash-1017` (id `chatcmpl-…`) dan `deepseek-v4.1-flash`
(id `cmb-…`). Awalan 2.000 token muncul di kedua jalur; yang berbeda hanya pelaporan
usage pada streaming.

Kesimpulan: ada awalan tetap ±2.000 token yang disisipkan router pada setiap permintaan,
tidak tergantung isi; dan pada streaming, awalan itu tidak ikut terhitung di `usage`. Streaming dengan `stream_options={"include_usage": True}` **bekerja**
(usage dikirim di chunk terakhir), sehingga jalur streaming layak dipakai.

---

## Perubahan yang dibuat

| Berkas | Perubahan |
|---|---|
| `novel_tr/usage_log.py` (baru) | Ledger `usage_log.jsonl`: satu baris per **percobaan**, `call_id` sama untuk semua percobaan satu panggilan. Mencatat status, attempt, http_status, error_type, `partial_chars`, prompt/completion/reasoning/cached/cache_write/total, `billed_total_tokens`, `estimated`, `usage_mismatch`, biaya, `prompt_fingerprint` (hash 12 karakter — bukan isi pesan). API key disaring dari pesan error. Plus `aggregate()` untuk penjumlahan per model/router/peran. |
| `novel_tr/llm.py` | Retry manual terkendali: `LLM_MAX_RETRIES` (default 2 → maks 3 percobaan), backoff eksponensial + batas, hanya untuk error yang aman diulang (408/409/425/429/5xx/timeout/koneksi); 400/401/403/404 langsung gagal. Setiap percobaan dicatat. Dukungan streaming + `include_usage`, dengan fallback bila router menolak `stream_options`. Penghitungan token: `total_tokens` sebagai dasar, reasoning tidak dobel, cache bertarif sendiri. Estimasi lokal ditandai `estimated`. Header/ID respons ikut dicatat. |
| `novel_tr/config.py` | `LLM_MAX_RETRIES`, `LLM_RETRY_BASE_DELAY`, `LLM_RETRY_MAX_DELAY`, `LLM_STREAM`, `MAX_PROMPT_TOKENS`, `PRICE_CACHED_INPUT_PER_MTOK`, `USAGE_LOG_PATH`. Semua opsional; default mempertahankan perilaku lama. |
| `novel_tr/prompts.py` | `max_prompt_tokens`: batas keras konteks. Urutan pemangkasan: paragraf sebelumnya → digest → ringkasan bab → fakta. Paragraf yang diterjemahkan **tidak pernah** dipangkas. |
| `novel_tr/pipeline.py`, `scripts/retranslate_pronouns.py` | Meneruskan batas token (`style.tokens.max_prompt_tokens` menimpa nilai global). |
| `test_usage.py` (baru) | Tiga tes (non-stream / streaming / history+tools), mencetak usage router, total dari log lokal, biaya menurut tarif lokal, lalu meminta angka dashboard untuk dibandingkan. |
| `sum_usage.py` (baru) | Menjumlahkan `usage_log.jsonl` per model, per router, per peran; menghitung percobaan gagal, panggilan yang punya retry, estimasi, dan mismatch. Membandingkan dengan tabel `usage` di SQLite. |
| `tests/test_usage_accounting.py` (baru) | 10 uji offline: reasoning termasuk/tidak, mismatch total, cache bertarif, estimasi, penulisan log, penyaringan API key, pemangkasan konteks. |

Tidak ada perubahan pada logika bisnis (QC, glosarium, EPUB, cache terjemahan) dan tidak ada
perubahan skema SQLite.

---

## Yang belum bisa dipastikan dari sisi klien

1. Apakah router tetap menagih permintaan yang timeout/terputus di klien. Sekarang setiap
   kejadian itu punya baris log (`status: retry|failed`, `partial_chars`, `elapsed_s`), jadi
   bisa dicocokkan dengan dashboard.
2. Apakah router melakukan retry internal ke penyedia upstream (tidak terlihat dari klien,
   karena tidak ada `x-request-id`).
3. Apakah dashboard memakai tarif berbeda untuk token cache/reasoning (router selalu
   melaporkan `cached_tokens: 0`, `reasoning_tokens: 0` untuk model ini).
4. Apakah awalan ±2.000 token itu disengaja (system prompt internal router) atau bug
   penyisipan ganda.
5. Apakah router tetap menagih 2.000 token itu pada permintaan streaming yang usage-nya
   hanya melaporkan 50 (F9). Ini yang paling menentukan: kalau ya, setiap permintaan
   streaming menagih ±2.000 token yang tidak terlihat di `usage` maupun di dashboard —
   persis pola keluhan awal.

Data yang bisa dikirim ke pemilik router: `usage_log.jsonl` (satu baris per percobaan, lengkap
dengan `call_id`, `attempt`, `request_id` bila ada, token, dan status) + `usage_test_result.json`
+ screenshot pengurangan kredit dashboard untuk tiga tes tersebut.

---

## Cara pakai

```bash
# 1. Jalankan tiga tes tagihan (butuh GRIPHUB_API_KEY di .env)
python test_usage.py                 # interaktif, isi angka dashboard
python test_usage.py --no-input      # tanpa tanya-jawab

# 2. Jumlahkan seluruh ledger
python sum_usage.py
python sum_usage.py --json --since 2026-11-20

# 3. Pemakaian normal tetap sama
python -m novel_tr translate --series Overlord
```

Setiap panggilan model sekarang menulis satu baris ke `usage_log.jsonl`, termasuk yang gagal.
Untuk menyalakan streaming di jalur produksi: `LLM_STREAM=1` di `.env`.
