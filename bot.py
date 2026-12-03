import os
import requests
import time
import re
from bs4 import BeautifulSoup
from dotenv import load_dotenv
from urllib.parse import urljoin, urlparse
from datetime import datetime

load_dotenv()

# ==========================================
# AYARLAR (BASEROW)
# ==========================================
BASEROW_TOKEN = os.environ.get("BASEROW_TOKEN")
BASEROW_TABLE_ID = "1197624"

if not BASEROW_TOKEN:
    print("❌ HATA: BASEROW_TOKEN bulunamadı!")
    exit()

HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,image/apng,*/*;q=0.8",
    "Accept-Language": "tr-TR,tr;q=0.9,en-US;q=0.8,en;q=0.7",
}

def format_date(date_str):
    now = datetime.now()
    if not date_str:
        return now.strftime("%Y-%m-%d")
    date_str = date_str.strip()
    if len(date_str) >= 10 and date_str[4] == "-" and date_str[7] == "-":
        return date_str[:10]

    # Önce GG.AA.YYYY veya GG/AA/YYYY formatını kontrol et (Örn: 05.11.2026)
    num_match = re.search(r"\b(0?[1-9]|[12][0-9]|3[01])[./-](0?[1-9]|1[012])[./-](202\d)\b", date_str)
    if num_match:
        return f"{num_match.group(3)}-{num_match.group(2).zfill(2)}-{num_match.group(1).zfill(2)}"

    aylar = {
        "Ocak": "01", "Şubat": "02", "Mart": "03", "Nisan": "04",
        "Mayıs": "05", "Haziran": "06", "Temmuz": "07", "Ağustos": "08",
        "Eylül": "09", "Ekim": "10", "Kasım": "11", "Aralık": "12",
        "Oca": "01", "Şub": "02", "Mar": "03", "Nis": "04",
        "May": "05", "Haz": "06", "Tem": "07", "Ağu": "08",
        "Eyl": "09", "Eki": "10", "Kas": "11", "Ara": "12",
    }
    try:
        match_year = re.search(r"202\d", date_str)
        year = match_year.group(0) if match_year else str(now.year)

        match_day = re.search(r"\b(0?[1-9]|[12][0-9]|3[01])\b", date_str)
        day = match_day.group(0).zfill(2) if match_day else now.strftime("%d")

        month = None
        for tr, num in aylar.items():
            if tr.lower() in date_str.lower():
                month = num
                break

        if not month:
            month = now.strftime("%m")

        return f"{year}-{month}-{day}"
    except Exception:
        return now.strftime("%Y-%m-%d")

# ==========================================
# KREDİSİZ AKILLI SEKTÖREL ÖZET MOTORU (PYTHON)
# ==========================================
def akilli_sektorel_ozet_olustur(baslik, tam_metin, portal):
    if not tam_metin or len(tam_metin.strip()) < 40:
        return f"• {baslik}\n\n📌 Odak Alanı: Genel Sektörel Gelişme ({portal})"

    temiz_metin = re.sub(r"\s+", " ", tam_metin).strip()
    ham_cumleler = re.split(r"(?<=[.!?])\s+", temiz_metin)

    cop_ifadeler = [
        "devamını oku", "tıklayınız", "abone ol", "paylaş", "etiketler",
        "ilgili haberler", "bizi takip edin", "izinsiz olarak kopyalanıp",
    ]

    cumleler = [
        c.strip() for c in ham_cumleler
        if 35 <= len(c.strip()) <= 380 and not any(cop in c.lower() for cop in cop_ifadeler)
    ]

    if not cumleler:
        kisa = temiz_metin[:320].rsplit(" ", 1)[0] + "..."
        return f"• {kisa}\n\n📌 Odak Alanı: Genel Sektörel Gelişme ({portal})"

    anahtar_kelimeler = {
        "forklift": 4, "ekskavatör": 4, "vinç": 4, "loder": 4, "yükleyici": 4,
        "istif": 4, "transpalet": 4, "platform": 3, "dozer": 4, "maden": 4,
        "şantiye": 3, "lojistik": 4, "depo": 4, "antrepo": 4, "beton": 4,
        "santral": 3, "filo": 3, "teslimat": 4, "ihale": 4, "yatırım": 4,
        "fabrika": 4, "osb": 4, "tesis": 4, "üretim": 3, "ihracat": 3,
        "ton": 3, "adet": 3, "milyon": 4, "milyar": 4, "2026": 3, "2027": 4,
    }

    puanli = []
    for idx, cumle in enumerate(cumleler):
        puan = 6 if idx == 0 else (3 if idx == 1 else 0)
        cl = cumle.lower()
        for k, w in anahtar_kelimeler.items():
            if k in cl:
                puan += w
        if re.search(r"\b\d+([.,]\d+)?\s*(%|ton|adet|milyon|milyar|kw|hp|tl|dolar|euro)\b", cl):
            puan += 5
        puanli.append((puan, idx, cumle))

    secilenler = sorted(sorted(puanli, key=lambda x: x[0], reverse=True)[:4], key=lambda x: x[1])
    maddeler = [
        "• " + re.sub(
            r"(\b\d+(?:[.,]\d+)?\s*(?:%|ton|adet|milyon|milyar|kW|HP|TL|Dolar|Euro|USD|EUR)\b)",
            r"**\1**",
            c,
            flags=re.I,
        )
        for _, _, c in secilenler
    ]

    metin_tumu = (baslik + " " + tam_metin).lower()
    odaklar = []
    if any(k in metin_tumu for k in ["forklift", "istif", "transpalet", "depo", "lojistik", "antrepo"]):
        odaklar.append("İstif & Depo Lojistiği")
    if any(k in metin_tumu for k in ["ekskavatör", "loder", "şantiye", "inşaat", "beton", "maden", "vinç"]):
        odaklar.append("İş Makineleri & Saha Operasyonları")
    if any(k in metin_tumu for k in ["yatırım", "ihracat", "leasing", "finans", "ihale", "pazar", "milyon", "milyar"]):
        odaklar.append("Yatırım, İhale & Pazar Dinamikleri")

    odak_metni = " | ".join(odaklar) if odaklar else "Genel Sektörel Gelişme"
    return "\n".join(maddeler) + f"\n\n📌 Odak Alanı: {odak_metni} ({portal})"

# ==========================================
# MÜKERRER KAYIT KONTROLÜ & BASEROW İŞLEMLERİ
# ==========================================
def get_existing_urls():
    existing = set()
    url = f"https://api.baserow.io/api/database/rows/table/{BASEROW_TABLE_ID}/?user_field_names=true&size=200&order_by=-id"
    try:
        res = requests.get(url, headers={"Authorization": f"Token {BASEROW_TOKEN}"}, timeout=20)
        if res.status_code == 200:
            for row in res.json().get("results", []):
                if row.get("url"):
                    existing.add(row["url"].strip())
            print(f"📋 Baserow'dan {len(existing)} mevcut haber URL'si alındı.")
    except Exception as e:
        print(f"⚠️ Baserow URL kontrol hatası: {e}")
    return existing

def upload_image_to_baserow(img_url):
    if not img_url:
        return None
    try:
        parsed = urlparse(img_url)
        referer_domain = f"{parsed.scheme}://{parsed.netloc}/" if parsed.netloc else img_url
        img_res = requests.get(
            img_url,
            headers={"User-Agent": HEADERS["User-Agent"], "Referer": referer_domain},
            timeout=15,
        )
        if img_res.status_code != 200 or len(img_res.content) < 200:
            print(f"   ⚠️ Görsel indirilemedi (HTTP {img_res.status_code})")
            return None

        clean_name = img_url.split("/")[-1].split("?")[0]
        if not clean_name.lower().endswith((".jpg", ".jpeg", ".png", ".webp")):
            clean_name += ".jpg"

        res = requests.post(
            "https://api.baserow.io/api/user-files/upload-file/",
            headers={"Authorization": f"Token {BASEROW_TOKEN}"},
            files={"file": (clean_name, img_res.content)},
            timeout=25,
        )
        if res.status_code in [200, 201]:
            uploaded_name = res.json().get("name")
            print(f"   📥 Baserow Dosyası Oluştu: {uploaded_name}")
            return uploaded_name
    except Exception as e:
        print(f"   ❌ Görsel Aktarım Hatası: {e}")
    return None

def safe_create(fields, existing_urls):
    haber_url = fields.get("url", "").strip()
    if haber_url in existing_urls:
        print(f"   ⏭️ Zaten kayıtlı, atlandı: {fields.get('haber_basligi', '')[:45]}...")
        return False

    img_url = fields.get("gorsel", "")
    print(f"   📸 Bulunan Görsel URL: {img_url if img_url else 'YOK'}")

    uploaded_name = upload_image_to_baserow(img_url) if img_url else None
    fields["gorsel"] = [{"name": uploaded_name}] if uploaded_name else []

    ham_metin = fields.get("Haber", "").strip()
    if not ham_metin:
        ham_metin = "Metin okunamadı."
        fields["Haber"] = ham_metin

    fields["haber_ozeti"] = akilli_sektorel_ozet_olustur(
        fields.get("haber_basligi", ""),
        ham_metin,
        fields.get("portal", ""),
    )

    print(f"   📅 Tarih: {fields['yayin_tarihi']} | 📝 Ham Metin: {len(ham_metin)} karakter")

    res = requests.post(
        f"https://api.baserow.io/api/database/rows/table/{BASEROW_TABLE_ID}/?user_field_names=true",
        headers={"Authorization": f"Token {BASEROW_TOKEN}", "Content-Type": "application/json"},
        json=fields,
        timeout=20,
    )
    if res.status_code in [200, 201]:
        existing_urls.add(haber_url)
        print(f"   ✅ Kayıt Başarılı: {fields['haber_basligi'][:45]}...")
        time.sleep(0.5)
        return True
    else:
        print(f"   ❌ Kayıt Hatası ({res.status_code}): {res.text}")
    return False

# ==========================================
# 4 YENİ SİTE TARAMA FONKSİYONLARI (1'ER HABER TEST)
# ==========================================

# 1. KARGO HABER
def scrape_kargo_haber(existing_urls):
    print("\n--- Test Tarama: Kargo Haber ---")
    base_url = "https://www.kargohaber.com"
    try:
        r = requests.get("https://www.kargohaber.com/lojistik-haberleri-10hk-p1.htm", timeout=20, headers=HEADERS)
        soup = BeautifulSoup(r.content, "html.parser")

        # part1 (manşet) + news_box_view .item_detailed (listelenen haberler)
        adaylar = []
        part1 = soup.select_one(".news_block_view .part1")
        if part1 and part1.select_one("a.content"):
            a_tag = part1.select_one("a.content")
            baslik_span = a_tag.find("span")
            baslik = baslik_span.get_text(strip=True) if baslik_span else a_tag.get_text(strip=True)
            dt = part1.select_one("span.date").get_text(strip=True) if part1.select_one("span.date") else ""
            adaylar.append((urljoin(base_url, a_tag["href"]), baslik, dt))

        for item in soup.select(".news_box_view .item.item_detailed"):
            a_tag = item.select_one("a.content")
            if not a_tag:
                continue
            title_span = a_tag.select_one("span.title")
            baslik = title_span.get_text(strip=True) if title_span else a_tag.get_text(strip=True)
            dt = item.select_one("span.date").get_text(strip=True) if item.select_one("span.date") else ""
            adaylar.append((urljoin(base_url, a_tag["href"]), baslik, dt))

        for link, baslik, dt in adaylar:
            if link in existing_urls:
                continue
            print(f"   🔎 İçeriğe giriliyor: {baslik[:40]}...")
            inner_r = requests.get(link, timeout=20, headers=HEADERS)
            inner_soup = BeautifulSoup(inner_r.content, "html.parser")

            detail_box = inner_soup.select_one(".news_detail")
            img_url = ""
            if detail_box:
                img_tag = detail_box.select_one("img.image")
                if img_tag and img_tag.get("src"):
                    img_url = urljoin(base_url, img_tag["src"].split("?")[0])
                date_p = detail_box.select_one("p.date")
                if date_p:
                    dt = date_p.get_text(strip=True)

            blocks = []
            if detail_box:
                spot = detail_box.select_one("h2.short_content")
                if spot and spot.get_text(strip=True):
                    blocks.append(spot.get_text(strip=True))
                text_div = detail_box.select_one(".text_content")
                if text_div:
                    for p in text_div.find_all(["p", "h2", "h3", "li"]):
                        txt = re.sub(r"\s+", " ", p.get_text(" ", strip=True)).strip()
                        if txt and len(txt) > 5 and txt not in blocks:
                            blocks.append(txt)

            tam_metin = "\n\n".join(blocks)
            safe_create({
                "haber_basligi": baslik,
                "gorsel": img_url,
                "Haber": tam_metin,
                "yayin_tarihi": format_date(dt),
                "portal": "Kargo Haber",
                "url": link,
            }, existing_urls)
            return
    except Exception as e:
        print(f"Hata (Kargo Haber): {e}")

# 2. THBB (TÜRKİYE HAZIR BETON BİRLİĞİ)
def scrape_thbb(existing_urls):
    print("\n--- Test Tarama: THBB ---")
    base_url = "https://www.thbb.org"
    try:
        r = requests.get("https://www.thbb.org/haberler", timeout=20, headers=HEADERS)
        soup = BeautifulSoup(r.content, "html.parser")

        for art in soup.select(".entries article.entry"):
            title_a = art.select_one("h3.entry-title a")
            if not title_a:
                continue
            baslik = title_a.get_text(strip=True)
            link = urljoin(base_url, title_a["href"])
            if link in existing_urls:
                continue

            # Dikkat: datetime 2013 sabit, gerçek tarih time etiketinin içindeki metin (05.11.2026)
            time_el = art.select_one(".entry-date time")
            dt = time_el.get_text(strip=True) if time_el else ""

            list_img = art.select_one("figure.entry-thumbnail img")
            vitrin_img = urljoin(base_url, list_img["src"]) if (list_img and list_img.get("src")) else ""

            print(f"   🔎 İçeriğe giriliyor: {baslik[:40]}...")
            inner_r = requests.get(link, timeout=20, headers=HEADERS)
            inner_soup = BeautifulSoup(inner_r.content, "html.parser")

            single_art = inner_soup.select_one("article.entry.style-single")
            img_url = vitrin_img
            blocks = []

            if single_art:
                hero_img = single_art.select_one("figure.entry-thumbnail img")
                if hero_img and hero_img.get("src"):
                    img_url = urljoin(base_url, hero_img["src"])

                content_div = single_art.select_one(".entry-content")
                if content_div:
                    # <hr> ve sonrasındaki paylaşım alanını kes
                    hr_tag = content_div.find("hr")
                    if hr_tag:
                        for sib in hr_tag.find_next_siblings():
                            sib.decompose()
                        hr_tag.decompose()

                    for tag in content_div.find_all(["p", "h2", "h3", "li"]):
                        txt = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()
                        if txt and len(txt) > 5 and txt not in blocks:
                            blocks.append(txt)

            tam_metin = "\n\n".join(blocks)
            safe_create({
                "haber_basligi": baslik,
                "gorsel": img_url,
                "Haber": tam_metin,
                "yayin_tarihi": format_date(dt),
                "portal": "THBB",
                "url": link,
            }, existing_urls)
            return
    except Exception as e:
        print(f"Hata (THBB): {e}")

# 3. MAKİNA STORE
def scrape_makina_store(existing_urls):
    print("\n--- Test Tarama: Makina Store ---")
    base_url = "https://makinastore.com"
    try:
        r = requests.get("https://makinastore.com/haberler", timeout=20, headers=HEADERS)
        soup = BeautifulSoup(r.content, "html.parser")

        for card in soup.select("article.news-article-card"):
            title_a = card.select_one('h2 a[data-ux="article-title"]')
            if not title_a:
                continue
            baslik = title_a.get_text(strip=True)
            link = urljoin(base_url, title_a["href"])
            if link in existing_urls:
                continue

            time_el = card.select_one("p.story-meta time")
            dt = time_el.get("datetime") if (time_el and time_el.get("datetime")) else ""

            list_img = card.select_one(".news-article-thumbnail picture img")
            vitrin_img = list_img["src"] if (list_img and list_img.get("src")) else ""

            print(f"   🔎 İçeriğe giriliyor: {baslik[:40]}...")
            inner_r = requests.get(link, timeout=20, headers=HEADERS)
            inner_soup = BeautifulSoup(inner_r.content, "html.parser")

            img_url = vitrin_img
            hero_img = inner_soup.select_one("figure.article-hero picture img")
            if hero_img and hero_img.get("src"):
                img_url = hero_img["src"]

            blocks = []
            standfirst = inner_soup.select_one("p.article-standfirst")
            if standfirst and standfirst.get_text(strip=True):
                blocks.append(standfirst.get_text(strip=True))

            prose_div = inner_soup.select_one("div.ty-prose")
            if prose_div:
                for tag in prose_div.find_all(["p", "h2", "h3", "li"]):
                    txt = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()
                    if txt and len(txt) > 5 and txt not in blocks:
                        blocks.append(txt)

            tam_metin = "\n\n".join(blocks)
            safe_create({
                "haber_basligi": baslik,
                "gorsel": img_url,
                "Haber": tam_metin,
                "yayin_tarihi": format_date(dt),
                "portal": "Makina Store",
                "url": link,
            }, existing_urls)
            return
    except Exception as e:
        print(f"Hata (Makina Store): {e}")

# 4. MADENCİLİK TÜRKİYE
def scrape_madencilik_turkiye(existing_urls):
    print("\n--- Test Tarama: Madencilik Türkiye ---")
    try:
        r = requests.get("https://madencilikturkiye.com/haberler/", timeout=20, headers=HEADERS)
        soup = BeautifulSoup(r.content, "html.parser")

        for mod in soup.select(".td_module_wrap"):
            title_a = mod.select_one("h3.entry-title a")
            if not title_a:
                continue
            baslik = title_a.get_text(strip=True)
            link = title_a["href"].strip()
            if link in existing_urls:
                continue

            time_el = mod.select_one("time.entry-date")
            dt = time_el.get("datetime") if (time_el and time_el.get("datetime")) else ""

            thumb_img = mod.select_one("img.entry-thumb")
            vitrin_img = ""
            if thumb_img:
                vitrin_img = thumb_img.get("data-img-url") or thumb_img.get("src") or ""

            print(f"   🔎 İçeriğe giriliyor: {baslik[:40]}...")
            inner_r = requests.get(link, timeout=20, headers=HEADERS)
            inner_soup = BeautifulSoup(inner_r.content, "html.parser")

            img_url = vitrin_img
            feat_a = inner_soup.select_one(".td-post-featured-image a")
            if feat_a and feat_a.get("href") and not feat_a["href"].startswith("data:"):
                img_url = feat_a["href"]
            else:
                feat_img = inner_soup.select_one(".td-post-featured-image img")
                if feat_img:
                    img_url = feat_img.get("data-lazy-src") or feat_img.get("src") or vitrin_img

            blocks = []
            content_div = inner_soup.select_one(".td-post-content")
            if content_div:
                # Reklamları ve sondaki UYARI / WhatsApp abonelik kutusunu temizle
                for junk in content_div.select(".awac-wrapper, .td-a-rec, script, style, figure"):
                    junk.decompose()

                for tag in content_div.find_all(["p", "h2", "h3", "li"]):
                    txt = re.sub(r"\s+", " ", tag.get_text(" ", strip=True)).strip()
                    if not txt or len(txt) <= 5:
                        continue
                    if "izinsiz olarak kopyalanıp" in txt.lower() or "kaynak gösterilmeden kullanılması" in txt.lower():
                        continue
                    if txt not in blocks:
                        blocks.append(txt)

            tam_metin = "\n\n".join(blocks)
            safe_create({
                "haber_basligi": baslik,
                "gorsel": img_url,
                "Haber": tam_metin,
                "yayin_tarihi": format_date(dt),
                "portal": "Madencilik Türkiye",
                "url": link,
            }, existing_urls)
            return
    except Exception as e:
        print(f"Hata (Madencilik Türkiye): {e}")

if __name__ == "__main__":
    print("📊 4 YENİ SİTE TESTİ BAŞLIYOR (Her Siteden 1 Haber)...")
    existing_urls = get_existing_urls()

    scrape_kargo_haber(existing_urls)
    scrape_thbb(existing_urls)
    scrape_makina_store(existing_urls)
    scrape_madencilik_turkiye(existing_urls)

    print("\n🏁 TEST TAMAMLANDI.")
