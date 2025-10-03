import smtplib
import os
from email.mime.multipart import MIMEMultipart
from email.mime.text import MIMEText
import asyncio
import logging
from datetime import datetime
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger
from sqlalchemy.orm import sessionmaker
from contextlib import contextmanager

logger = logging.getLogger(__name__)

class EmailScheduler:
    def __init__(self):
        self.scheduler = AsyncIOScheduler()
        self.SessionLocal = None
    
    def set_database(self, engine):
        """ตั้งค่า database engine"""
        self.SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
    
    @contextmanager
    def get_db_session(self):
        """Get database session for email scheduler"""
        if not self.SessionLocal:
            raise Exception("Database not configured. Call set_database() first.")
        session = self.SessionLocal()
        try:
            yield session
            session.commit()
        except Exception as e:
            session.rollback()
            logger.error(f"Database error in email scheduler: {e}")
            raise
        finally:
            session.close()

    async def send_aqi_alerts_every_5min(self):
        """
        ตรวจสอบค่าล่าสุดของทุก location ที่มีผู้สมัครไว้ทุกๆ 5 นาที
        และส่งอีเมลทันทีเมื่อ AQI > 91
        """
        try:
            logger.info("Running 5-min AQI check...")
            with self.get_db_session() as db:
                from api.notification_routes import send_aqi_alert_email_to_subscribers
                send_aqi_alert_email_to_subscribers(db)
                logger.info("5-min AQI check completed")
        except Exception as e:
            logger.error(f"Error in 5-min AQI check: {e}")

    def start_scheduler(self):
        """เริ่ม scheduler (ตรวจทุก 5 นาที พร้อม cooldown system)"""
        try:
            if self.scheduler.running:
                logger.info("Email scheduler is already running")
                return

            # ลบ job เก่า (ถ้ามี) ป้องกันซ้ำ
            try:
                for job in self.scheduler.get_jobs():
                    self.scheduler.remove_job(job.id)
            except Exception:
                pass

            self.scheduler.add_job(
                func=self.send_aqi_alerts_every_5min,
                trigger=IntervalTrigger(minutes=5),
                id='aqi_alert_every_5min',
                name='Check AQI & send alerts every 5 minutes',
                replace_existing=True,
                max_instances=1
            )
            self.scheduler.start()
            logger.info("Email scheduler started - AQI alerts every 5 minutes (AQI > 91)")
        except Exception as e:
            logger.error(f"Error starting email scheduler: {e}")
    
    def stop_scheduler(self):
        """หยุด email scheduler"""
        try:
            if self.scheduler.running:
                self.scheduler.shutdown()
                logger.info("Email scheduler stopped")
        except Exception as e:
            logger.error(f"Error stopping email scheduler: {e}")
    
    def get_status(self):
        """ดูสถานะ scheduler"""
        if not self.scheduler.running:
            return {"status": "stopped", "jobs": []}
        jobs = []
        for job in self.scheduler.get_jobs():
            jobs.append({
                "id": job.id,
                "name": job.name,
                "next_run": job.next_run_time.isoformat() if job.next_run_time else None,
                "trigger": str(job.trigger)
            })
        return {"status": "running", "jobs": jobs}

email_scheduler = EmailScheduler()

def send_verification_email(email: str, token: str):
    """ส่งอีเมลยืนยันบัญชี"""
    msg = MIMEMultipart()
    msg['From'] = f"ECP Air Quality <{os.getenv('EMAIL')}>"
    msg['To'] = email
    msg['Subject'] = "กรุณายืนยันอีเมลของคุณ"

    body = f"""
    <html>
    <body style="font-family: Arial, sans-serif; background-color: #f4f4f9; margin: 0; padding: 0;">
        <div style="width: 100%; max-width: 600px; margin: 0 auto; background-color: #ffffff; padding: 20px; border-radius: 8px; box-shadow: 0 4px 10px rgba(0, 0, 0, 0.1);">
            <h1 style="color: #53CDFF; text-align: center;">ยืนยันอีเมลของคุณ</h1>
            <p style="color: #333333; font-size: 16px; line-height: 1.5; text-align: center;">กรุณาคลิกลิงก์ด้านล่างเพื่อยืนยันอีเมลของคุณและเิ่มใช้งานระบบ:</p>
            <a href="https://rmuti.airqualityindex.online/email-verified?token={token}"
                style="display: block; 
                      padding: 12px 40px; 
                      background-color: #53CDFF; 
                      color: #ffffff; 
                      text-decoration: none; 
                      border-radius: 50px; 
                      text-align: center; 
                      font-weight: bold; 
                      margin-top: 20px; 
                      margin-left: auto; 
                      margin-right: auto; 
                      font-size: 16px; 
                      box-shadow: 0 4px 10px rgba(0, 0, 0, 0.2); 
                      transition: all 0.3s ease-in-out;
                      text-transform: uppercase;
                      letter-spacing: 1px;
                      border: 2px solid #53CDFF;
                      max-width: 250px;
                      width: 100%;
                      cursor: pointer;">ยืนยันอีเมล</a>
        </div>
    </body>
    </html>
    """
    msg.attach(MIMEText(body, 'html'))
    try:
        server = smtplib.SMTP('smtp.gmail.com', 587)
        server.starttls()
        server.login(os.getenv("EMAIL"), os.getenv("EMAIL_PASSWORD"))
        server.sendmail(os.getenv("EMAIL"), email, msg.as_string())
        server.quit()
        print("Verification email sent successfully!")
    except Exception as e:
        print(f"Error sending verification email: {e}")

def send_reset_email(email: str, token: str):
    """ส่งอีเมลรีเซ็ตรหัสผ่าน"""
    msg = MIMEMultipart()
    msg['From'] = f"ECP Air Quality <{os.getenv('EMAIL')}>"
    msg['To'] = email
    msg['Subject'] = "ลิงก์รีเซ็ตรหัสผ่าน"

    body = f"""
<html>
<body style="font-family: Arial, sans-serif; background-color: #f4f4f9; margin: 0; padding: 0;">
    <div style="width: 100%; max-width: 600px; margin: 0 auto; background-color: #ffffff; padding: 20px; border-radius: 8px; box-shadow: 0 4px 10px rgba(0, 0, 0, 0.1);">
        <h1 style="color: #53CDFF; text-align: center;">รีเซ็ตรหัสผ่านของคุณ</h1>
        <p style="color: #333333; font-size: 16px; line-height: 1.5; text-align: center;">
            กรุณาคลิกลิงก์ด้านล่างเพื่อรีเซ็ตรหัสผ่านของคุณ
        </p>

        <!-- Reset Button -->
        <a href="https://rmuti.airqualityindex.online/reset-password?token={token}"
            style="display: block; 
                  padding: 12px 40px; 
                  background-color: #53CDFF; 
                  color: #ffffff; 
                  text-decoration: none; 
                  border-radius: 50px; 
                  text-align: center; 
                  font-weight: bold; 
                  margin-top: 20px; 
                  margin-left: auto; 
                  margin-right: auto; 
                  font-size: 16px; 
                  box-shadow: 0 4px 10px rgba(0, 0, 0, 0.2); 
                  transition: all 0.3s ease-in-out;
                  text-transform: uppercase;
                  letter-spacing: 1px;
                  border: 2px solid #53CDFF;
                  max-width: 250px;
                  width: 100%;
                  cursor: pointer;">
            รีเซ็ตรหัสผ่าน
        </a>
    </div>
</body>
</html>
    """
    msg.attach(MIMEText(body, 'html'))
    try:
        server = smtplib.SMTP('smtp.gmail.com', 587)
        server.starttls()
        server.login(os.getenv("EMAIL"), os.getenv("EMAIL_PASSWORD"))
        server.sendmail(os.getenv("EMAIL"), email, msg.as_string())
        server.quit()
        print("Reset email sent successfully!")
    except smtplib.SMTPAuthenticationError as auth_error:
        print(f"Authentication Error: {auth_error}")
    except smtplib.SMTPException as e:
        print(f"SMTP Error: {e}")
    except Exception as e:
        print(f"Error sending reset email: {e}")

def send_welcome_email(email: str, location: str):
    """ส่งอีเมลต้อนรับการสมัครรับการแจ้งเตือน"""
    msg = MIMEMultipart()
    msg['From'] = f"ECP Air Quality <{os.getenv('EMAIL')}>"
    msg['To'] = email
    msg['Subject'] = "ยืนยันการสมัครรับการแจ้งเตือนคุณภาพอากาศ"

    body = f"""
<html>
    <body style="font-family:'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;background-color:#f4f4f9;margin:0;padding:20px;">
        <div style="width:100%;max-width:600px;margin:0 auto;background-color:#ffffff;border-radius:12px;box-shadow:0 6px 20px rgba(0,0,0,0.1);overflow:hidden;">
            <!-- Header Section -->
            <div style="background:linear-gradient(135deg,#53CDFF,#45aef0);color:white;padding:25px;text-align:center;">
                <h1 style="margin:0;font-size:24px;font-weight:600;">🎉 ยินดีต้อนรับสู่ระบบแจ้งเตือนคุณภาพอากาศ</h1>
                <p style="margin:5px 0 0 0;font-size:16px;opacity:0.9;">ขอบคุณที่สมัครรับการแจ้งเตือนของเรา</p>
            </div>
            
            <!-- Content Section -->
            <div style="padding:30px;">
                <!-- User Info Box -->
                <div style="background-color:#e1f6ff;padding:20px;border-left:4px solid #53CDFF;margin:20px 0;border-radius:8px;box-shadow:0 2px 8px rgba(0,0,0,0.05);">
                    <p style="margin:0;color:#333;font-size:16px;"><strong>📧 อีเมลของคุณ:</strong> {email}</p>
                    <p style="margin:8px 0 0 0;color:#333;font-size:16px;"><strong>📍 พื้นที่ที่เลือก:</strong> {location}</p>
                </div>
                
                <!-- Alert Info -->
                <div style="background-color:#fff4e6;padding:20px;border-left:4px solid #ff9f43;margin:20px 0;border-radius:8px;">
                    <h3 style="margin:0 0 10px 0;color:#d35400;font-size:18px;">🚨 ระบบแจ้งเตือน</h3>
                    <p style="margin:0;color:#333;font-size:16px;line-height:1.6;">
                        <strong>ระบบจะตรวจสอบคุณภาพอากาศอย่างต่อเนื่อง และส่งอีเมลแจ้งเตือนเมื่อคุณภาพอากาศเริ่มมีผลกระทบต่อสุขภาพ</strong>
                    </p>
                </div>
                
                <!-- Features -->
                <div style="margin:25px 0;">
                    <h3 style="color:#0077aa;font-size:18px;margin-bottom:15px;">✨ คุณสมบัติของระบบ</h3>
                    <ul style="color:#555;font-size:14px;line-height:1.8;margin:0;padding-left:20px;">
                        <li>ตรวจสอบคุณภาพอากาศทุก 5 นาที</li>
                        <li>แจ้งเตือนเมื่อระดับคุณภาพอากาศเปลี่ยนแปลง</li>
                        <li>ไม่ส่งซ้ำภายใน 3 ชั่วโมง (ยกเว้นระดับเปลี่ยน)</li>
                        <li>ข้อมูลครบถ้วน: AQI (คำนวณจาก PM2.5), PM10, CO2, อุณหภูมิ, ความชื้น</li>
                        <li>คำแนะนำสำหรับการดูแลสุขภาพ</li>
                    </ul>
                </div>
                
                <!-- Footer -->
                <div style="margin-top:30px;padding-top:20px;border-top:1px solid #e0e0e0;text-align:center;">
                    <p style="color:#666;font-size:14px;margin:0;">💌 ขอบคุณที่ใช้บริการแจ้งเตือนคุณภาพอากาศ ECP Air Quality</p>
                    <p style="color:#999;font-size:12px;margin:5px 0 0 0;">หากไม่ต้องการรับอีเมลแจ้งเตือน กรุณาติดต่อทีมงาน</p>
                </div>
            </div>
        </div>
    </body>
</html>
    """
    msg.attach(MIMEText(body, 'html'))
    try:
        server = smtplib.SMTP('smtp.gmail.com', 587)
        server.starttls()
        server.login(os.getenv("EMAIL"), os.getenv("EMAIL_PASSWORD"))
        server.sendmail(os.getenv("EMAIL"), email, msg.as_string())
        server.quit()
        print(f"Welcome email sent successfully to {email}")
        return True
    except smtplib.SMTPAuthenticationError as auth_error:
        print(f"Authentication Error: {auth_error}")
        return False
    except smtplib.SMTPException as e:
        print(f"SMTP Error: {e}")
        return False
    except Exception as e:
        print(f"Error sending welcome email: {e}")
        return False

def send_daily_aqi_email(email: str, location: str, avg_data: dict):
    """ส่งอีเมลแจ้งเตือนคุณภาพอากาศ"""
    msg = MIMEMultipart()
    msg['From'] = f"ECP Air Quality <{os.getenv('EMAIL')}>"
    aqi_value = avg_data.get("AQI")
    msg['To'] = email
    msg['Subject'] = f"🚨 แจ้งเตือนคุณภาพอากาศ {location}"

    def aqi_to_color(v):
        if v is None: return "#9CA3AF"
        if v <= 50: return "#10B981"    # เขียว - ดีมาก
        if v <= 100: return "#F59E0B"   # เหลือง - ปานกลาง  
        if v <= 150: return "#EF4444"   # ส้ม - เริ่มมีผลกระทบ
        if v <= 200: return "#DC2626"   # แดง - มีผลต่อสุขภาพ
        if v <= 300: return "#7C3AED"   # ม่วง - แย่มาก
        return "#374151"                # เทาเข้ม - อันตราย
    
    def get_aqi_level(v):
        if v is None: return "ไม่มีข้อมูล"
        if v <= 50: return "ดีมาก"
        if v <= 100: return "ปานกลาง" 
        if v <= 150: return "เริ่มมีผลกระทบ"
        if v <= 200: return "มีผลต่อสุขภาพ"
        if v <= 300: return "แย่มาก"
        return "อันตราย"

    aqi_color = aqi_to_color(aqi_value)
    aqi_level = get_aqi_level(aqi_value)

    field_names = {
        "AQI": "ดัชนีคุณภาพอากาศ (AQI)",
        "PM2_5": "PM2.5 (μg/m³)",
        "PM10": "PM10 (μg/m³)", 
        "PM1": "PM1 (μg/m³)",
        "PM4": "PM4 (μg/m³)",
        "CO2": "คาร์บอนไดออกไซด์ (ppm)",
        "temperature": "อุณหภูมิ (°C)",
        "humidity": "ความชื้น (%)"
    }

    rows_html = ""
    for field, thai_name in field_names.items():
        value = avg_data.get(field)
        if value is None:
            rows_html += f"""
            <tr style="border-bottom:1px solid #e0e0e0;">
              <td style="padding:15px;text-align:left;font-weight:600;color:#555;">{thai_name}</td>
              <td style="padding:15px;text-align:center;color:#999;font-style:italic;">ไม่มีข้อมูล</td>
            </tr>"""
            continue

        if field == "AQI":
            try:
                vtxt = f"{int(round(float(value)))}"
            except (ValueError, TypeError):
                vtxt = str(value)
            circle = f"""
            <div style="width:50px;height:50px;border-radius:50%;border:4px solid {aqi_color};
                        background:{aqi_color};color:white;font-weight:700;font-size:16px;line-height:42px;
                        text-align:center;margin:0 auto;box-shadow:0 2px 8px rgba(0,0,0,0.15);">{vtxt}</div>"""
            rows_html += f"""
            <tr style="border-bottom:1px solid #e0e0e0;background-color:#f8f9fa;">
              <td style="padding:15px;text-align:left;font-weight:600;color:#555;">{thai_name}</td>
              <td style="padding:15px;text-align:center;">
                {circle}
                <div style="margin-top:8px;font-size:13px;color:{aqi_color};font-weight:600;">{aqi_level}</div>
              </td>
            </tr>"""
        else:
            if field in ["CO2", "temperature", "humidity"]:
                try:
                    display_value = f"{float(value):.1f}" if field in ["temperature", "humidity"] else f"{int(round(float(value)))}"
                except (ValueError, TypeError):
                    display_value = str(value)
            else:
                try:
                    display_value = f"{float(value):.1f}"
                except (ValueError, TypeError):
                    display_value = str(value)
                    
            rows_html += f"""
            <tr style="border-bottom:1px solid #e0e0e0;">
              <td style="padding:15px;text-align:left;font-weight:600;color:#555;">{thai_name}</td>
              <td style="padding:15px;text-align:center;font-weight:700;color:#333;font-size:18px;">{display_value}</td>
            </tr>"""

    # เพิ่มเวลาในการแจ้งเตือน
    import pytz
    bangkok_tz = pytz.timezone('Asia/Bangkok')
    current_time = datetime.now(bangkok_tz).strftime("%d/%m/%Y %H:%M น.")

    body = f"""
<html>
  <body style="font-family:'Segoe UI', Tahoma, Geneva, Verdana, sans-serif;background-color:#f4f4f9;margin:0;padding:20px;">
    <div style="width:100%;max-width:600px;margin:0 auto;background-color:#ffffff;border-radius:12px;box-shadow:0 6px 20px rgba(0,0,0,0.1);overflow:hidden;">
      <!-- Header -->
      <div style="background:linear-gradient(135deg,#EF4444,#DC2626);color:white;padding:25px;text-align:center;">
        <h1 style="margin:0;font-size:24px;font-weight:600;">🚨 แจ้งเตือนคุณภาพอากาศ</h1>
        <p style="margin:5px 0 0 0;font-size:16px;opacity:0.9;">📍 {location} | {current_time}</p>
      </div>
      
      <!-- Alert Message -->
      <div style="padding:20px;background-color:#fef2f2;border-left:4px solid #EF4444;margin:0;">
        <p style="color:#DC2626;font-size:18px;font-weight:600;margin:0;text-align:center;">
          ⚠️ คุณภาพอากาศในพื้นที่ของคุณไม่ดี 
        </p>
        <p style="color:#7F1D1D;font-size:14px;margin:8px 0 0 0;text-align:center;">
          กรุณาหลีกเลี่ยงกิจกรรมกลางแจ้งและสวมหน้ากากป้องกัน
        </p>
      </div>
      
      <!-- Data Table -->
      <div style="padding:20px;">
        <table style="width:100%;border-collapse:collapse;background-color:#fafafa;border-radius:8px;overflow:hidden;box-shadow:0 2px 8px rgba(0,0,0,0.05);">
          <thead>
            <tr style="background:linear-gradient(135deg,#3B82F6,#2563EB);">
              <th style="padding:15px;text-align:left;color:white;font-weight:600;font-size:16px;">รายการ</th>
              <th style="padding:15px;text-align:center;color:white;font-weight:600;font-size:16px;">ค่าปัจจุบัน</th>
            </tr>
          </thead>
          <tbody>
            {rows_html}
          </tbody>
        </table>
        
        <!-- Health Advice -->
        <div style="margin-top:20px;padding:20px;background-color:#ecfdf5;border-left:4px solid #10B981;border-radius:8px;">
          <h3 style="margin:0 0 10px 0;color:#047857;font-size:16px;">💡 คำแนะนำสำหรับสุขภาพ</h3>
          <ul style="margin:0;color:#065f46;font-size:14px;line-height:1.6;padding-left:20px;">
            <li>หลีกเลี่ยงกิจกรรมกลางแจ้งที่ใช้แรงมาก</li>
            <li>สวมหน้ากาก N95 หรือ PM2.5 เมื่อออกจากบ้าน</li>
            <li>ปิดหน้าต่างและใช้เครื่องกรองอากาศในบ้าน</li>
            <li>ดื่มน้ำให้เพียงพอและพักผ่อนให้เพียงพอ</li>
          </ul>
        </div>
        
        <!-- Footer -->
        <div style="margin-top:30px;padding-top:20px;border-top:1px solid #e0e0e0;text-align:center;">
          <p style="color:#666;font-size:14px;margin:0;">💌 ขอบคุณที่ใช้บริการแจ้งเตือนคุณภาพอากาศ ECP Air Quality</p>
          <p style="color:#999;font-size:12px;margin:5px 0 0 0;">ระบบตรวจสอบอย่างต่อเนื่อง | แจ้งเตือนเมื่อคุณภาพอากาศไม่ดี</p>
        </div>
      </div>
    </div>
  </body>
</html>
    """
    msg.attach(MIMEText(body, 'html'))
    try:
        server = smtplib.SMTP('smtp.gmail.com', 587)
        server.starttls()
        server.login(os.getenv("EMAIL"), os.getenv("EMAIL_PASSWORD"))
        server.sendmail(os.getenv("EMAIL"), email, msg.as_string())
        server.quit()
        print(f"Air quality alert email sent to {email} ({location})")
        return True
    except Exception as e:
        print(f"Error sending air quality email: {e}")
        return False