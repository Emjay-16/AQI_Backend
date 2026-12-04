<div align="center">

# 🌿 Air Quality Monitoring API

**บริการ API สำหรับติดตามคุณภาพอากาศ จัดการอุปกรณ์ตรวจวัด และแจ้งเตือนเมื่อค่า AQI สูง**

[FastAPI](https://fastapi.tiangolo.com/) · PostgreSQL · InfluxDB · Docker

</div>

---

## ภาพรวม

โปรเจกต์นี้เป็น REST API สำหรับระบบติดตามคุณภาพอากาศ รองรับการรับข้อมูลจากอุปกรณ์เซนเซอร์ การดูข้อมูลย้อนหลัง การจัดการผู้ใช้และอุปกรณ์ ตลอดจนการแจ้งเตือนทางอีเมลเมื่อคุณภาพอากาศอยู่ในระดับที่ควรเฝ้าระวัง

### ความสามารถหลัก

- 📡 รับและเรียกดูข้อมูลคุณภาพอากาศจาก InfluxDB พร้อมข้อมูลสรุปและกราฟตามช่วงเวลา
- 🧭 จัดการ Node และตรวจสอบสถานะอุปกรณ์โดยอัตโนมัติทุก 5 นาที
- 👤 สมัครสมาชิก เข้าสู่ระบบ ยืนยันอีเมล และจัดการโปรไฟล์
- 🔔 สมัครรับการแจ้งเตือน AQI ทางอีเมล พร้อมระบบ cooldown ลดการส่งซ้ำ
- 🐳 รันแอปด้วย Docker Compose

## เทคโนโลยีและภาพรวมระบบ

| ส่วนประกอบ | หน้าที่ |
|---|---|
| FastAPI | REST API และ OpenAPI documentation |
| PostgreSQL + SQLAlchemy | ผู้ใช้ โหนด และข้อมูลการสมัครแจ้งเตือน |
| InfluxDB | ข้อมูลเซนเซอร์และประวัติคุณภาพอากาศ |
| APScheduler | ตรวจสอบข้อมูลและส่งการแจ้งเตือนตามรอบ |
| Docker Compose | สภาพแวดล้อมสำหรับรันบริการ |

```text
Sensor ──> FastAPI ──> InfluxDB
                 ├──> PostgreSQL
                 └──> Email notifications
```

## เริ่มต้นใช้งาน

### สิ่งที่ต้องมี

- Docker และ Docker Compose **หรือ** Python 3.10+
- PostgreSQL และ InfluxDB ที่เข้าถึงได้จากแอป
- บัญชีอีเมลสำหรับ SMTP (หากต้องการใช้การยืนยันบัญชี/การแจ้งเตือน)

### ตั้งค่าตัวแปรแวดล้อม

สร้างไฟล์ `api/.env` จากตัวอย่าง:

```powershell
Copy-Item api\.env.example api\.env
```

หรือบน macOS/Linux:

```bash
cp api/.env.example api/.env
```

แก้ค่าการเชื่อมต่อฐานข้อมูลและบริการอีเมลใน `api/.env` ก่อนเริ่มระบบ อย่านำไฟล์ `.env` หรือ token จริงขึ้น Git

หากรันหลัง reverse proxy ที่ใช้ path prefix `/eng.rmuti` ให้ตั้ง `ROOT_PATH=/eng.rmuti`; สำหรับการพัฒนาในเครื่องให้เว้นค่านี้ว่าง

### รันด้วย Docker Compose

จากโฟลเดอร์ `ProjectAPI`:

```bash
docker compose up --build
```

API จะเปิดที่ `http://localhost:8080` และเอกสาร Swagger UI อยู่ที่ `http://localhost:8080/docs`

### รันในเครื่องเพื่อพัฒนา

จากโฟลเดอร์ `ProjectAPI`:

```bash
python -m venv .venv
```

เปิดใช้งาน virtual environment แล้วติดตั้ง dependencies:

```powershell
.\.venv\Scripts\Activate.ps1
pip install -r api\requirements.txt
uvicorn api.main:app --reload --host 0.0.0.0 --port 8080
```

บน macOS/Linux:

```bash
source .venv/bin/activate
pip install -r api/requirements.txt
uvicorn api.main:app --reload --host 0.0.0.0 --port 8080
```

## กลุ่ม API

เส้นทาง API หลักแบ่งตามหน้าที่ดังนี้:

| Prefix | หน้าที่ |
|---|---|
| `/aqi` | ส่งข้อมูลและเรียกดูค่าคุณภาพอากาศ |
| `/auth` | สมัครสมาชิก เข้าสู่ระบบ และจัดการบัญชีผู้ใช้ |
| `/node` | จัดการ Node และตรวจสอบสถานะ |
| `/notification` | สมัคร/ยกเลิกการแจ้งเตือนและดูสถานะ scheduler |

ดูรายละเอียด request/response และทดลองเรียก API ได้จาก Swagger UI ที่ `/docs`

## โครงสร้างโปรเจกต์

```text
ProjectAPI/
├── api/
│   ├── aqi_routes.py          # API และการประมวลผลข้อมูล AQI
│   ├── node_routes.py         # จัดการ Node และสถานะอุปกรณ์
│   ├── notification_routes.py # การสมัครรับการแจ้งเตือน
│   ├── user_routes.py         # บัญชีผู้ใช้และการยืนยันตัวตน
│   ├── email_service.py       # อีเมลและ scheduler
│   ├── models.py              # SQLAlchemy models
│   ├── database.py            # การตั้งค่าฐานข้อมูลและ session
│   ├── constants.py           # ค่าคงที่ร่วม
│   ├── main.py                # ประกอบแอป FastAPI
│   └── requirements.txt       # Python dependencies
├── Dockerfile
├── docker-compose.yml
└── README.md
```

## แนวทางพัฒนาต่อ

- แยก route modules ขนาดใหญ่เป็น router ตาม resource/use case พร้อมย้าย business logic ไป service layer
- เพิ่ม automated tests สำหรับ authentication, CRUD และการคำนวณ/แจ้งเตือน AQI
- เพิ่ม linting และ type checking ใน CI เพื่อให้รูปแบบโค้ดสม่ำเสมอ
- จัดการ schema ด้วย migration tool ก่อนเปลี่ยนโครงสร้างฐานข้อมูล

## หมายเหตุด้านการตั้งค่า

โปรเจกต์ต้องใช้ค่าจาก `api/.env` สำหรับ PostgreSQL, InfluxDB, JWT และ SMTP ตรวจสอบว่าค่าเหล่านี้ตั้งครบและถูกต้องก่อนเริ่มแอป หากข้อมูลลับเคยถูกเผยแพร่หรืออยู่ใน Git history แล้ว ให้เปลี่ยน/เพิกถอน credential เหล่านั้นด้วย
