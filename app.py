import os, sqlite3
from flask import Flask, render_template, request, redirect, url_for, flash, session
from datetime import datetime, timedelta
from werkzeug.utils import secure_filename
import json

def generate_ssl_cert():
    """Eğer sertifika yoksa self-signed SSL sertifikası oluşturur."""
    if os.path.exists('cert.pem') and os.path.exists('key.pem'):
        return
    import ipaddress
    from cryptography import x509
    from cryptography.x509.oid import NameOID
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    subject = issuer = x509.Name([
        x509.NameAttribute(NameOID.COMMON_NAME, u"Minnes Stok Takip"),
        x509.NameAttribute(NameOID.ORGANIZATION_NAME, u"Minnes"),
    ])
    san_ips = [x509.IPAddress(ipaddress.IPv4Address('127.0.0.1'))]
    try:
        import socket
        local_ip = socket.gethostbyname(socket.gethostname())
        san_ips.append(x509.IPAddress(ipaddress.IPv4Address(local_ip)))
    except Exception:
        pass

    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(datetime.utcnow())
        .not_valid_after(datetime.utcnow() + timedelta(days=3650))
        .add_extension(x509.SubjectAlternativeName(san_ips), critical=False)
        .sign(key, hashes.SHA256())
    )
    with open('key.pem', 'wb') as f:
        f.write(key.private_bytes(serialization.Encoding.PEM,
                                  serialization.PrivateFormat.TraditionalOpenSSL,
                                  serialization.NoEncryption()))
    with open('cert.pem', 'wb') as f:
        f.write(cert.public_bytes(serialization.Encoding.PEM))
    print("SSL sertifikası oluşturuldu: cert.pem / key.pem")

app = Flask(__name__)
app.secret_key = "minnes_pro_final_2026_x9k"
app.jinja_env.add_extension('jinja2.ext.do')
app.config['UPLOAD_FOLDER'] = 'static/uploads'

ADMIN_SIFRE = "minnes2026"

AYLAR_TR = {
    1: 'Ocak', 2: 'Şubat', 3: 'Mart', 4: 'Nisan',
    5: 'Mayıs', 6: 'Haziran', 7: 'Temmuz', 8: 'Ağustos',
    9: 'Eylül', 10: 'Ekim', 11: 'Kasım', 12: 'Aralık'
}

if not os.path.exists('static/uploads'): os.makedirs('static/uploads')

def get_db():
    conn = sqlite3.connect('stok_takip.db')
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    conn.execute('''CREATE TABLE IF NOT EXISTS urunler
                 (id INTEGER PRIMARY KEY AUTOINCREMENT, ad TEXT, kategori TEXT,
                  marka TEXT, model TEXT, mevcut_stok INTEGER DEFAULT 0,
                  kritik_seviye INTEGER DEFAULT 3, birim_fiyat REAL DEFAULT 0,
                  para_birimi TEXT DEFAULT '₺', resim TEXT)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS hareketler
                 (id INTEGER PRIMARY KEY AUTOINCREMENT, urun_id INTEGER, tip TEXT,
                  miktar INTEGER, fiyat REAL, para_birimi TEXT, kisi TEXT, tarih TEXT,
                  not_alan TEXT)''')
    conn.execute('''CREATE TABLE IF NOT EXISTS ayarlar
                 (anahtar TEXT PRIMARY KEY, deger TEXT)''')
    try:
        conn.execute('ALTER TABLE hareketler ADD COLUMN not_alan TEXT')
    except Exception:
        pass
    try:
        conn.execute("ALTER TABLE urunler ADD COLUMN birim TEXT DEFAULT 'Adet'")
    except Exception:
        pass
    conn.commit()
    conn.close()

@app.context_processor
def inject_globals():
    conn = get_db()
    rows = conn.execute("SELECT anahtar, deger FROM ayarlar").fetchall()
    conn.close()
    d = {r['anahtar']: r['deger'] for r in rows}
    return {
        'depo_sorumlusu': {
            'ad': d.get('depo_ad', ''),
            'birim': d.get('depo_birim', ''),
            'foto': d.get('depo_foto', '')
        }
    }

def save_file(file):
    if file and file.filename != '':
        filename = secure_filename(file.filename)
        filename = datetime.now().strftime("%Y%m%d%H%M%S_") + filename
        file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))
        return filename
    return None

def buyuk_harf(s):
    """Model dışındaki tüm metin alanları için büyük harfe çevirir."""
    return s.strip().upper() if s and s.strip() else (s or '')

def model_format(s):
    """Model alanı için her kelimenin ilk harfini büyük yapar."""
    return s.strip().title() if s and s.strip() else (s or '')

def _gecmis_query(tarih_db, tip_filtre):
    query = "SELECT h.*, u.ad, u.marka, u.model, u.kategori, u.birim FROM hareketler h JOIN urunler u ON h.urun_id = u.id WHERE h.tarih LIKE ?"
    params = [tarih_db + '%']
    if tip_filtre == 'giris':
        query += " AND h.tip = 'GİRİŞ'"
    elif tip_filtre == 'cikis':
        query += " AND h.tip = 'ÇIKIŞ'"
    query += " ORDER BY h.id DESC"
    return query, params

def _gecmis_query_haftalik(secili_tarih, tip_filtre):
    dt = datetime.strptime(secili_tarih, '%Y-%m-%d')
    week_start = dt - timedelta(days=dt.weekday())
    gunler = [(week_start + timedelta(days=i)).strftime('%d.%m.%Y') for i in range(7)]
    like_clauses = ' OR '.join(['h.tarih LIKE ?' for _ in gunler])
    query = f"SELECT h.*, u.ad, u.marka, u.model, u.kategori, u.birim FROM hareketler h JOIN urunler u ON h.urun_id = u.id WHERE ({like_clauses})"
    params = [g + '%' for g in gunler]
    if tip_filtre == 'giris':
        query += " AND h.tip = 'GİRİŞ'"
    elif tip_filtre == 'cikis':
        query += " AND h.tip = 'ÇIKIŞ'"
    query += " ORDER BY h.id DESC"
    return query, params

def _gecmis_query_aylik(secili_tarih, tip_filtre):
    dt = datetime.strptime(secili_tarih, '%Y-%m-%d')
    pattern = f"__.{dt.strftime('%m.%Y')}%"
    query = "SELECT h.*, u.ad, u.marka, u.model, u.kategori, u.birim FROM hareketler h JOIN urunler u ON h.urun_id = u.id WHERE h.tarih LIKE ?"
    params = [pattern]
    if tip_filtre == 'giris':
        query += " AND h.tip = 'GİRİŞ'"
    elif tip_filtre == 'cikis':
        query += " AND h.tip = 'ÇIKIŞ'"
    query += " ORDER BY h.id DESC"
    return query, params


@app.route('/depo_sorumlusu_kaydet', methods=['POST'])
def depo_sorumlusu_kaydet():
    ad = buyuk_harf(request.form.get('depo_ad', ''))
    birim = buyuk_harf(request.form.get('depo_birim', ''))
    conn = get_db()
    foto_dosya = save_file(request.files.get('depo_foto'))
    conn.execute("INSERT OR REPLACE INTO ayarlar (anahtar, deger) VALUES ('depo_ad', ?)", (ad,))
    conn.execute("INSERT OR REPLACE INTO ayarlar (anahtar, deger) VALUES ('depo_birim', ?)", (birim,))
    if foto_dosya:
        conn.execute("INSERT OR REPLACE INTO ayarlar (anahtar, deger) VALUES ('depo_foto', ?)", (foto_dosya,))
    conn.commit()
    conn.close()
    return redirect(request.referrer or url_for('index'))


@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        if request.form.get('sifre', '') == ADMIN_SIFRE:
            session['admin'] = True
            return redirect(url_for('index'))
        return render_template('login.html', hata=True)
    return render_template('login.html', hata=False)

@app.route('/logout')
def logout():
    session.pop('admin', None)
    return redirect(url_for('login'))

@app.route('/')
def index():
    if not session.get('admin'):
        return redirect(url_for('login'))
    conn = get_db()
    urunler = conn.execute('SELECT * FROM urunler ORDER BY kategori, ad').fetchall()
    kritik_sayisi = sum(1 for u in urunler if u['mevcut_stok'] <= u['kritik_seviye'])
    toplam_deger = sum(u['mevcut_stok'] * u['birim_fiyat'] for u in urunler if u['para_birimi'] == '₺')
    kritik_urunler = [u for u in urunler if u['mevcut_stok'] <= u['kritik_seviye']]
    kategori_stok = {}
    for u in urunler:
        k = u['kategori'] or 'Diğer'
        kategori_stok[k] = kategori_stok.get(k, 0) + u['mevcut_stok']
    son_hareketler = conn.execute(
        'SELECT h.*, u.ad FROM hareketler h JOIN urunler u ON h.urun_id = u.id ORDER BY h.id DESC LIMIT 6'
    ).fetchall()
    conn.close()
    return render_template('index.html', urunler=urunler, kritik_sayisi=kritik_sayisi,
                           toplam_deger=toplam_deger, kritik_urunler=kritik_urunler,
                           kategori_stok=kategori_stok, son_hareketler=son_hareketler,
                           datetime_now=datetime.now().strftime("%d.%m.%Y"))

@app.route('/stoklar')
def stoklar():
    conn = get_db()
    rows = conn.execute('SELECT * FROM urunler').fetchall()
    urunler = rows
    urunler_list = [dict(r) for r in rows]

    kategoriler = conn.execute('SELECT DISTINCT kategori FROM urunler WHERE kategori IS NOT NULL AND kategori != ""').fetchall()
    markalar = conn.execute('SELECT DISTINCT marka FROM urunler WHERE marka IS NOT NULL AND marka != ""').fetchall()
    modeller = conn.execute('SELECT DISTINCT model FROM urunler WHERE model IS NOT NULL AND model != ""').fetchall()

    son_girisler_rows = conn.execute(
        "SELECT urun_id, MAX(tarih) as son_tarih FROM hareketler WHERE tip='GİRİŞ' GROUP BY urun_id"
    ).fetchall()
    son_giris_tarihi = {r['urun_id']: r['son_tarih'].split(' ')[0] for r in son_girisler_rows if r['son_tarih']}

    conn.close()
    return render_template('stoklar.html',
                           urunler=urunler,
                           urunler_list=urunler_list,
                           kategoriler=kategoriler,
                           markalar=markalar,
                           modeller=modeller,
                           son_giris_tarihi=son_giris_tarihi)

@app.route('/islem_yap', methods=['POST'])
def islem_yap():
    is_tipi = request.form.get('islem_tipi')
    conn = get_db()
    try:
        file = request.files.get('resim_file')
        yeni_resim = save_file(file)

        if is_tipi == 'yeni':
            birim = request.form.get('para_birimi_yeni', '₺')
            fiyat_raw = request.form.get('fiyat', '').strip() or '0'
            fiyat = float(fiyat_raw)
            stok = int(request.form.get('stok', '0').strip() or '0')
            resim = yeni_resim or "minnes_logo.jpeg"
            ad = buyuk_harf(request.form.get('ad', ''))
            kategori = buyuk_harf(request.form.get('kategori', ''))
            marka = buyuk_harf(request.form.get('marka', ''))
            model = model_format(request.form.get('model', ''))
            birim_olcek = request.form.get('birim', 'Adet')
            usta = buyuk_harf(request.form.get('usta', ''))
            cur = conn.cursor()
            cur.execute('''INSERT INTO urunler (ad, kategori, marka, model, birim, mevcut_stok, birim_fiyat, para_birimi, resim)
                           VALUES (?,?,?,?,?,?,?,?,?)''',
                        (ad, kategori, marka, model, birim_olcek, stok, fiyat, birim, resim))
            uid = cur.lastrowid
            conn.execute('INSERT INTO hareketler (urun_id, tip, miktar, fiyat, para_birimi, kisi, tarih) VALUES (?, "GİRİŞ", ?, ?, ?, ?, ?)',
                         (uid, stok, fiyat, birim, usta, datetime.now().strftime("%d.%m.%Y %H:%M")))
        else:
            uid = request.form.get('urun_id', '').strip()
            if not uid:
                return redirect(url_for('stoklar'))
            usta = buyuk_harf(request.form.get('usta', ''))
            miktar = int(request.form.get('ek_stok', '0').strip() or '0')
            fiyat_raw = request.form.get('yeni_fiyat', '').strip()
            birim = request.form.get('para_birimi', '₺')
            if fiyat_raw:
                fiyat = float(fiyat_raw)
                conn.execute('UPDATE urunler SET mevcut_stok = mevcut_stok + ?, birim_fiyat = ?, para_birimi = ? WHERE id = ?',
                             (miktar, fiyat, birim, uid))
            else:
                mevcut = conn.execute('SELECT birim_fiyat, para_birimi FROM urunler WHERE id = ?', (uid,)).fetchone()
                fiyat = mevcut['birim_fiyat'] if mevcut else 0
                birim = mevcut['para_birimi'] if mevcut else '₺'
                conn.execute('UPDATE urunler SET mevcut_stok = mevcut_stok + ? WHERE id = ?', (miktar, uid))
            conn.execute('INSERT INTO hareketler (urun_id, tip, miktar, fiyat, para_birimi, kisi, tarih) VALUES (?, "GİRİŞ", ?, ?, ?, ?, ?)',
                         (uid, miktar, fiyat, birim, usta, datetime.now().strftime("%d.%m.%Y %H:%M")))
        conn.commit()
    finally:
        conn.close()
    return redirect(url_for('stoklar'))

@app.route('/stok_cikis', methods=['POST'])
def stok_cikis():
    uid = request.form.get('urun_id', '').strip()
    miktar_raw = request.form.get('miktar', '').strip()
    if not uid or not miktar_raw:
        return redirect(url_for('talep'))
    miktar = int(miktar_raw)
    personel = buyuk_harf(request.form.get('personel', ''))
    not_alan = buyuk_harf(request.form.get('not', '').strip())
    conn = get_db()
    urun = conn.execute('SELECT ad, birim FROM urunler WHERE id = ?', (uid,)).fetchone()
    urun_adi = urun['ad'] if urun else 'Ürün'
    urun_birim = urun['birim'] if urun and urun['birim'] else 'Adet'
    conn.execute('UPDATE urunler SET mevcut_stok = mevcut_stok - ? WHERE id = ?', (miktar, uid))
    conn.execute('INSERT INTO hareketler (urun_id, tip, miktar, kisi, tarih, not_alan) VALUES (?, "ÇIKIŞ", ?, ?, ?, ?)',
                 (uid, miktar, personel, datetime.now().strftime("%d.%m.%Y %H:%M"), not_alan))
    conn.commit()
    conn.close()
    return redirect(url_for('talep', ok='1', ad=urun_adi, miktar=miktar, kisi=personel, birim=urun_birim))

@app.route('/urun/<int:id>')
def urun_detay(id):
    conn = get_db()
    urun = conn.execute('SELECT * FROM urunler WHERE id = ?', (id,)).fetchone()
    gecmis = conn.execute('SELECT * FROM hareketler WHERE urun_id = ? ORDER BY id DESC', (id,)).fetchall()
    conn.close()
    return render_template('urun_detay.html', urun=urun, gecmis=gecmis)

@app.route('/talep')
def talep():
    conn = get_db()
    rows = conn.execute('SELECT * FROM urunler WHERE mevcut_stok > 0').fetchall()
    urunler = [dict(row) for row in rows]
    kategoriler = conn.execute('SELECT DISTINCT kategori FROM urunler WHERE mevcut_stok > 0').fetchall()
    son_cikislar = conn.execute('''SELECT h.*, u.ad FROM hareketler h
                                   JOIN urunler u ON h.urun_id = u.id
                                   WHERE h.tip="ÇIKIŞ" ORDER BY h.id DESC LIMIT 10''').fetchall()
    conn.close()
    return render_template('talep.html',
                           urunler=urunler,
                           kategoriler=kategoriler,
                           son_cikislar=son_cikislar)

@app.route('/urun_guncelle/<int:id>', methods=['POST'])
def urun_guncelle(id):
    conn = get_db()
    try:
        file = request.files.get('resim_file')
        yeni_resim = save_file(file)
        ad = buyuk_harf(request.form.get('ad', ''))
        kategori = buyuk_harf(request.form.get('kategori', ''))
        marka = buyuk_harf(request.form.get('marka', ''))
        model = model_format(request.form.get('model', ''))
        birim_olcek = request.form.get('birim', 'Adet')
        mevcut_stok = int(request.form.get('mevcut_stok', '0').strip() or '0')
        kritik_seviye = int(request.form.get('kritik_seviye', '3').strip() or '3')
        birim_fiyat = float(request.form.get('birim_fiyat', '0').strip() or '0')
        para_birimi = request.form.get('para_birimi', '₺')
        if yeni_resim:
            conn.execute('''UPDATE urunler SET ad=?, kategori=?, marka=?, model=?, birim=?,
                           mevcut_stok=?, kritik_seviye=?, birim_fiyat=?, para_birimi=?, resim=? WHERE id=?''',
                        (ad, kategori, marka, model, birim_olcek, mevcut_stok, kritik_seviye, birim_fiyat, para_birimi, yeni_resim, id))
        else:
            conn.execute('''UPDATE urunler SET ad=?, kategori=?, marka=?, model=?, birim=?,
                           mevcut_stok=?, kritik_seviye=?, birim_fiyat=?, para_birimi=? WHERE id=?''',
                        (ad, kategori, marka, model, birim_olcek, mevcut_stok, kritik_seviye, birim_fiyat, para_birimi, id))
        conn.commit()
    finally:
        conn.close()
    return redirect(url_for('stoklar'))



@app.route('/urun_sil/<int:id>', methods=['POST'])
def urun_sil(id):
    conn = get_db()
    try:
        conn.execute('DELETE FROM hareketler WHERE urun_id = ?', (id,))
        conn.execute('DELETE FROM urunler WHERE id = ?', (id,))
        conn.commit()
    finally:
        conn.close()
    return redirect(url_for('stoklar'))


@app.route('/gecmis')
def gecmis():
    secili_tarih = request.args.get('tarih', datetime.now().strftime('%Y-%m-%d'))
    tip_filtre = request.args.get('tip', '')
    mod = request.args.get('mod', 'gunluk')

    try:
        dt = datetime.strptime(secili_tarih, '%Y-%m-%d')
    except ValueError:
        dt = datetime.now()
        secili_tarih = dt.strftime('%Y-%m-%d')

    tarih_db = dt.strftime('%d.%m.%Y')

    conn = get_db()

    if mod == 'haftalik':
        query, params = _gecmis_query_haftalik(secili_tarih, tip_filtre)
        week_start = dt - timedelta(days=dt.weekday())
        week_end = week_start + timedelta(days=6)
        if week_start.month == week_end.month:
            bilgi_str = f"{week_start.day} - {week_end.day} {AYLAR_TR[week_end.month]} {week_end.year}"
        else:
            bilgi_str = f"{week_start.day} {AYLAR_TR[week_start.month]} - {week_end.day} {AYLAR_TR[week_end.month]} {week_end.year}"
    elif mod == 'aylik':
        query, params = _gecmis_query_aylik(secili_tarih, tip_filtre)
        bilgi_str = f"{AYLAR_TR[dt.month]} {dt.year}"
    else:
        mod = 'gunluk'
        query, params = _gecmis_query(tarih_db, tip_filtre)
        bilgi_str = tarih_db

    hareketler = conn.execute(query, params).fetchall()
    conn.close()

    return render_template('gecmis.html', hareketler=hareketler, secili_tarih=secili_tarih,
                           tarih_db=tarih_db, tip_filtre=tip_filtre, mod=mod, bilgi_str=bilgi_str)


@app.route('/gecmis_excel')
def gecmis_excel():
    import csv, io
    from flask import Response
    secili_tarih = request.args.get('tarih', datetime.now().strftime('%Y-%m-%d'))
    tip_filtre = request.args.get('tip', '')
    mod = request.args.get('mod', 'gunluk')

    try:
        dt = datetime.strptime(secili_tarih, '%Y-%m-%d')
    except ValueError:
        dt = datetime.now()
        secili_tarih = dt.strftime('%Y-%m-%d')

    tarih_db = dt.strftime('%d.%m.%Y')
    conn = get_db()

    if mod == 'haftalik':
        query, params = _gecmis_query_haftalik(secili_tarih, tip_filtre)
        week_start = dt - timedelta(days=dt.weekday())
        week_end = week_start + timedelta(days=6)
        dosya_adi = f"minnes_stok_hafta_{week_start.strftime('%d-%m-%Y')}_{week_end.strftime('%d-%m-%Y')}.csv"
    elif mod == 'aylik':
        query, params = _gecmis_query_aylik(secili_tarih, tip_filtre)
        dosya_adi = f"minnes_stok_{AYLAR_TR[dt.month]}_{dt.year}.csv"
    else:
        mod = 'gunluk'
        query, params = _gecmis_query(tarih_db, tip_filtre)
        dosya_adi = f"minnes_stok_{tarih_db.replace('.', '-')}.csv"

    hareketler = conn.execute(query, params).fetchall()
    conn.close()

    buf = io.StringIO()
    writer = csv.writer(buf, delimiter=';')
    writer.writerow(['Tarih', 'Saat', 'İşlem Tipi', 'Ürün Adı', 'Marka', 'Model',
                     'Kategori', 'Miktar', 'Birim Fiyat', 'Para Birimi', 'Sorumlu', 'Not'])
    for h in hareketler:
        tarih_parcalari = (h['tarih'] or '').split(' ')
        writer.writerow([
            tarih_parcalari[0] if tarih_parcalari else '',
            tarih_parcalari[1] if len(tarih_parcalari) > 1 else '',
            h['tip'] or '',
            h['ad'] or '',
            h['marka'] or '',
            h['model'] or '',
            h['kategori'] or '',
            h['miktar'] or 0,
            h['fiyat'] or 0,
            h['para_birimi'] or '',
            h['kisi'] or '',
            h['not_alan'] or '',
        ])

    return Response(
        '﻿' + buf.getvalue(),
        mimetype='text/csv; charset=utf-8',
        headers={'Content-Disposition': f'attachment; filename="{dosya_adi}"'}
    )

@app.route('/toplu_giris')
def toplu_giris():
    return render_template('toplu_giris.html')


@app.route('/toplu_giris_kaydet', methods=['POST'])
def toplu_giris_kaydet():

    ads        = request.form.getlist('ad[]')
    kategoris  = request.form.getlist('kategori[]')
    markas     = request.form.getlist('marka[]')
    model_vals = request.form.getlist('model[]')
    birimler   = request.form.getlist('birim[]')
    stoklar    = request.form.getlist('stok[]')
    fiyatlar   = request.form.getlist('fiyat[]')
    para_birs  = request.form.getlist('para_birimi[]')
    usta       = buyuk_harf(request.form.get('usta', ''))
    now        = datetime.now().strftime("%d.%m.%Y %H:%M")

    conn = get_db()
    kaydedilen = 0
    try:
        for i in range(len(ads)):
            ad = buyuk_harf(ads[i].strip()) if ads[i].strip() else ''
            if not ad:
                continue
            kategori = buyuk_harf(kategoris[i].strip()) if i < len(kategoris) else ''
            marka    = buyuk_harf(markas[i].strip())    if i < len(markas)    else ''
            model    = model_format(model_vals[i].strip()) if i < len(model_vals) else ''
            birim    = birimler[i]   if i < len(birimler)  else 'Adet'
            stok     = int(stoklar[i].strip()  or '0') if i < len(stoklar)  else 0
            fiyat    = float(fiyatlar[i].strip() or '0') if i < len(fiyatlar) else 0.0
            para     = para_birs[i]  if i < len(para_birs) else '₺'

            cur = conn.cursor()
            cur.execute(
                '''INSERT INTO urunler (ad, kategori, marka, model, birim, mevcut_stok,
                   birim_fiyat, para_birimi, resim) VALUES (?,?,?,?,?,?,?,?,?)''',
                (ad, kategori, marka, model, birim, stok, fiyat, para, 'minnes_logo.jpeg')
            )
            uid = cur.lastrowid
            if stok > 0:
                conn.execute(
                    'INSERT INTO hareketler (urun_id, tip, miktar, fiyat, para_birimi, kisi, tarih)'
                    ' VALUES (?, "GİRİŞ", ?, ?, ?, ?, ?)',
                    (uid, stok, fiyat, para, usta, now)
                )
            kaydedilen += 1
        conn.commit()
    finally:
        conn.close()

    return redirect(url_for('stoklar', toplu_ok=kaydedilen))


if __name__ == '__main__':
    init_db()
    app.run(host="0.0.0.0", port=5000)
