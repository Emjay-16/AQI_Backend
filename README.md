# Air Quality Monitoring API

[![Python](https://img.shields.io/badge/Python-3776AB?style=flat&logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat&logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![PostgreSQL](https://img.shields.io/badge/PostgreSQL-4169E1?style=flat&logo=postgresql&logoColor=white)](https://www.postgresql.org/)
[![InfluxDB](https://img.shields.io/badge/InfluxDB-22ADF6?style=flat&logo=influxdb&logoColor=white)](https://www.influxdata.com/)
[![Docker](https://img.shields.io/badge/Docker-2496ED?style=flat&logo=docker&logoColor=white)](https://www.docker.com/)

โปรเจกต์นี้เป็น REST API สำหรับระบบติดตามคุณภาพอากาศ ใช้รับและเรียกดูข้อมูลจากเซนเซอร์ จัดการผู้ใช้และอุปกรณ์ตรวจวัด (Node) รวมถึงส่งอีเมลแจ้งเตือนเมื่อคุณภาพอากาศถึงเกณฑ์ที่กำหนด

## ระบบทำงานอย่างไร

1. อุปกรณ์เซนเซอร์ส่งค่าคุณภาพอากาศมายัง API โดยใช้ Node Token
2. API บันทึกข้อมูลเซนเซอร์และให้บริการเรียกดูข้อมูลย้อนหลัง
3. ผู้ใช้จัดการบัญชี Node และการสมัครรับการแจ้งเตือนผ่าน API
4. ระบบตรวจสอบสถานะ Node และตรวจการแจ้งเตือนเป็นระยะทุก 5 นาที

## เทคโนโลยีที่ใช้

- Python และ FastAPI สำหรับสร้าง REST API
- PostgreSQL สำหรับข้อมูลผู้ใช้ Node และการสมัครรับการแจ้งเตือน
- InfluxDB สำหรับข้อมูลคุณภาพอากาศจากเซนเซอร์
- SQLAlchemy สำหรับเชื่อมต่อและจัดการข้อมูล PostgreSQL
- APScheduler สำหรับงานตรวจสอบและแจ้งเตือนตามเวลา
- Docker และ Docker Compose สำหรับรัน API

## แนวทางพัฒนาต่อ

- แยก route modules ขนาดใหญ่เป็น router ตาม resource/use case พร้อมย้าย business logic ไป service layer
- เพิ่ม automated tests สำหรับ authentication, CRUD และการคำนวณ/แจ้งเตือน AQI
- เพิ่ม linting และ type checking ใน CI เพื่อให้รูปแบบโค้ดสม่ำเสมอ
- จัดการ schema ด้วย migration tool ก่อนเปลี่ยนโครงสร้างฐานข้อมูล