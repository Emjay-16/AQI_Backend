from fastapi import APIRouter, HTTPException, Depends
from sqlalchemy.orm import Session
from sqlalchemy import or_, func
from pydantic import BaseModel, EmailStr
from typing import Optional
from datetime import datetime, timedelta
import logging
from fastapi.background import BackgroundTasks
import pytz

from api.models import *
from api.database import *
from api.email_service import send_welcome_email, send_daily_aqi_email
from api.aqi_routes import *


# Setup logger
logger = logging.getLogger(__name__)

notification_router = APIRouter(prefix="/notification", tags=["Notification"])

email_cooldown_cache = {}
COOLDOWN_HOURS = 3

class NotificationRequest(BaseModel):
    email: EmailStr
    location: str

class CustomHTTPException(HTTPException):
    def __init__(self, status_code: int, message: str):
        super().__init__(
            status_code=status_code,
            detail={
                "status": 0,
                "message": message,
                "data": {}
            }
        )

def handle_error(e: Exception):
    """ฟังก์ชันจัดการ error"""
    if isinstance(e, HTTPException):
        raise e
    logger.error(f"Unexpected error: {str(e)}")
    raise HTTPException(
        status_code=500,
        detail={
            "status": 0,
            "message": f"เกิดข้อผิดพลาด: {str(e)}",
            "data": {}
        }
    )

def validate_location(location: str, db: Session):
    """ตรวจสอบว่า location มี node อยู่หรือไม่"""
    node_exists = db.query(Nodes).filter(Nodes.location == location).first()
    return node_exists is not None

def calculate_aqi_from_pm25(pm25_value):
    """คำนวณ AQI จากค่า PM2.5 ตามเกณฑ์ US EPA"""
    if pm25_value is None:
        return None
    
    pm25 = float(pm25_value)
    
    breakpoints = [
        (0.0, 12.0, 0, 50),       # Good
        (12.1, 35.4, 51, 100),    # Moderate
        (35.5, 55.4, 101, 150),   # Unhealthy for Sensitive Groups
        (55.5, 150.4, 151, 200),  # Unhealthy
        (150.5, 250.4, 201, 300), # Very Unhealthy
        (250.5, 350.4, 301, 400), # Hazardous
        (350.5, 500.4, 401, 500)  # Hazardous (higher)
    ]
    
    for c_low, c_high, i_low, i_high in breakpoints:
        if c_low <= pm25 <= c_high:
            aqi = ((i_high - i_low) / (c_high - c_low)) * (pm25 - c_low) + i_low
            return round(aqi, 1)
    
    if pm25 > 500.4:
        return 500
    
    return None

def should_send_email_simple(email: str, location: str, current_aqi: float):
    """ตรวจสอบ cooldown อย่างง่าย (ใช้หน่วยความจำ)"""
    current_time = datetime.utcnow()
    
    cache_key = f"{email}_{location}"
    
    if current_aqi <= 91:
        if cache_key in email_cooldown_cache:
            del email_cooldown_cache[cache_key]
            print(f"AQI back to safe level (≤ 91) for {email} at {location}, cache cleared")
        return False, "AQI is safe (≤ 91)"
    
    if cache_key in email_cooldown_cache:
        last_sent = email_cooldown_cache[cache_key]["last_sent"]
        last_aqi = email_cooldown_cache[cache_key]["last_aqi"]       
        time_diff = current_time - last_sent
        cooldown_passed = time_diff.total_seconds() >= (COOLDOWN_HOURS * 3600)
        
        def get_aqi_level(aqi):
            if aqi <= 50: return "good"
            elif aqi <= 100: return "moderate"
            elif aqi <= 150: return "unhealthy_sensitive"
            elif aqi <= 200: return "unhealthy"
            elif aqi <= 300: return "very_unhealthy"
            else: return "hazardous"
        
        # ฟังก์ชันแปลงระดับเป็นตัวเลข (สำหรับเปรียบเทียบ)
        def get_aqi_level_number(aqi):
            if aqi <= 50: return 1      # good
            elif aqi <= 100: return 2   # moderate
            elif aqi <= 150: return 3   # unhealthy_sensitive
            elif aqi <= 200: return 4   # unhealthy
            elif aqi <= 300: return 5   # very_unhealthy
            else: return 6              # hazardous
        
        current_level = get_aqi_level(current_aqi)
        last_level = get_aqi_level(last_aqi)
        
        current_level_num = get_aqi_level_number(current_aqi)
        last_level_num = get_aqi_level_number(last_aqi)
        
        if current_level_num > last_level_num:
            return True, f"AQI level increased: {last_level} → {current_level}"
        
        if current_level_num < last_level_num:
            return False, f"AQI level decreased: {last_level} → {current_level} (no alert for decrease)"
        
        if current_level_num == last_level_num:
            if cooldown_passed:
                return True, f"{COOLDOWN_HOURS}-hour cooldown expired, still {current_level}"
            else:
                hours_left = COOLDOWN_HOURS - (time_diff.total_seconds() / 3600)
                return False, f"In {COOLDOWN_HOURS}-hour cooldown ({hours_left:.1f}hrs left), same level ({current_level})"
    
    return True, "First time alert"

def get_latest_data_for_location(location: str, db: Session):
    """ดึงข้อมูลจาก air_quality และคำนวณ AQI จาก PM2.5"""
    try:
        nodes = db.query(Nodes).filter(Nodes.location == location).all()
        node_names = [n.node_name for n in nodes if n.node_name]
        
        if not node_names:
            print(f"No nodes found for location: {location}")
            return None
        
        from api.aqi_routes import query_api, INFLUXDB_ORG, INFLUXDB_BUCKET
        
        print(f"Getting air quality data for location: {location} with nodes: {node_names}")
        
        for period in ["5m", "15m", "30m", "1h", "6h"]:
            try:
                query = f'''
                    from(bucket: "{INFLUXDB_BUCKET}")
                      |> range(start: -{period})
                      |> filter(fn: (r) => r["_measurement"] == "air_quality")
                      |> filter(fn: (r) => { ' or '.join([f'r["node_name"] == "{name}"' for name in node_names]) })
                      |> filter(fn: (r) => r["_field"] == "PM2_5" or r["_field"] == "PM10" or r["_field"] == "PM1" or r["_field"] == "PM4" or r["_field"] == "CO2" or r["_field"] == "temperature" or r["_field"] == "humidity")
                      |> group(columns: ["_field"])
                      |> last()
                      |> yield(name: "last")
                '''
                
                result = query_api.query(org=INFLUXDB_ORG, query=query)
                
                result_data = {}
                
                for table in result:
                    for record in table.records:
                        field = record.get_field()
                        value = record.get_value()
                        if value is not None and isinstance(value, (int, float)):
                            result_data[field] = round(float(value), 2)
                
                if result_data and "PM2_5" in result_data:
                    pm25_value = result_data["PM2_5"]
                    calculated_aqi = calculate_aqi_from_pm25(pm25_value)
                    
                    if calculated_aqi is not None:
                        result_data["AQI"] = calculated_aqi
                        print(f"Found air quality data for {location} in period {period}")
                        print(f"PM2.5: {pm25_value}, Calculated AQI: {calculated_aqi}")
                        print(f"Complete data: {result_data}")
                        return result_data
                    
            except Exception as period_error:
                print(f"Error querying period {period}: {period_error}")
                continue
        
        print(f"No air quality data found for {location}")
        return None
        
    except Exception as e:
        print(f"Error in get_latest_data_for_location: {e}")
        import traceback
        traceback.print_exc()
        return None

def send_aqi_alert_email_to_subscribers(db: Session):
    """ส่งอีเมลแจ้งเตือนเมื่อ AQI เกิน 91 ให้ผู้สมัครรับแจ้งเตือนทุก location (ใช้ข้อมูลจาก air_quality)"""
    try:
        locations = db.query(Notification.location).filter(Notification.is_active == True).distinct().all()
        if not locations:
            print("No active subscribers found")
            return

        total_sent = 0
        current_time = datetime.utcnow()

        for loc in locations:
            location = loc[0]
            print(f"Processing location: {location}")

            latest_data = get_latest_data_for_location(location, db)
            if not latest_data or "AQI" not in latest_data:
                print(f"No AQI data found for location: {location}")
                continue

            current_aqi = latest_data["AQI"]

            subscribers = db.query(Notification).filter(
                Notification.location == location,
                Notification.is_active == True
            ).all()

            for sub in subscribers:
                try:
                    should_send, reason = should_send_email_simple(sub.email, location, current_aqi)
                    
                    if should_send:
                        success = send_daily_aqi_email(sub.email, location, latest_data)
                        if success:
                            cache_key = f"{sub.email}_{location}"
                            email_cooldown_cache[cache_key] = {
                                "last_sent": current_time,
                                "last_aqi": current_aqi
                            }
                            
                            total_sent += 1
                            print(f"Alert sent to {sub.email} for {location} (AQI: {current_aqi:.1f}, PM2.5: {latest_data.get('PM2_5', 'N/A')}) - {reason}")
                        else:
                            print(f"Failed to send email to {sub.email}")
                    else:
                        print(f"Skip {sub.email}: {reason}")
                        
                except Exception as email_error:
                    print(f"Error sending alert email to {sub.email}: {email_error}")

        print(f"AQI alert email sending completed. Total emails sent: {total_sent}")

    except Exception as e:
        print(f"Error in send_aqi_alert_email_to_subscribers: {e}")
        import traceback
        traceback.print_exc()

@notification_router.get("/cooldown/status", summary="ดูสถานะ cooldown")
async def get_cooldown_status():
    """ดูสถานะ cooldown ของระบบ"""
    try:
        current_time = datetime.utcnow()
        
        cooldown_status = []
        for cache_key, data in email_cooldown_cache.items():
            email, location = cache_key.split("_", 1)
            last_sent = data["last_sent"]
            last_aqi = data["last_aqi"]
            
            time_diff = current_time - last_sent
            hours_since = time_diff.total_seconds() / 3600
            cooldown_remaining = max(0, COOLDOWN_HOURS - hours_since)
            
            cooldown_status.append({
                "email": email,
                "location": location,
                "last_sent": last_sent.isoformat(),
                "last_aqi": last_aqi,
                "hours_since_last": round(hours_since, 1),
                "cooldown_remaining_hours": round(cooldown_remaining, 1),
                "can_send_now": cooldown_remaining == 0
            })
        
        return {
            "status": 1,
            "message": "ดึงสถานะ cooldown สำเร็จ",
            "data": {
                "total_entries": len(cooldown_status),
                "cooldown_hours": COOLDOWN_HOURS,
                "cooldown_status": cooldown_status
            }
        }
        
    except Exception as e:
        raise handle_error(e)

@notification_router.delete("/cooldown/clear", summary="ล้าง cooldown cache")
async def clear_cooldown_cache():
    """ล้าง cooldown cache (สำหรับทดสอบ)"""
    try:
        global email_cooldown_cache
        cache_count = len(email_cooldown_cache)
        email_cooldown_cache.clear()
        
        return {
            "status": 1,
            "message": f"ล้าง cooldown cache สำเร็จ ({cache_count} entries ถูกลบ)",
            "data": {
                "cleared_entries": cache_count,
                "current_cache_size": len(email_cooldown_cache)
            }
        }
        
    except Exception as e:
        raise handle_error(e)

@notification_router.post("/scheduler/test-alert", summary="ทดสอบส่งอีเมลแจ้งเตือน AQI เกิน 91")
async def test_aqi_alert_email_sending(
    db: Session = Depends(get_db)
):
    """ทดสอบส่งอีเมลแจ้งเตือน AQI เกิน 91"""
    try:
        send_aqi_alert_email_to_subscribers(db)

        total_subscribers = db.query(Notification).filter(Notification.is_active == True).count()
        locations = db.query(Notification.location).filter(Notification.is_active == True).distinct().all()

        location_status = []
        for loc in locations:
            location = loc[0]
            data = get_latest_data_for_location(location, db)
            subscriber_count = db.query(Notification).filter(
                Notification.location == location,
                Notification.is_active == True
            ).count()
            aqi = data["AQI"] if data and "AQI" in data else None
            pm25 = data["PM2_5"] if data and "PM2_5" in data else None
            location_status.append({
                "location": location,
                "has_data": data is not None,
                "aqi": aqi,
                "pm25": pm25,
                "aqi_calculated_from_pm25": aqi is not None,
                "data_preview": data if data else "No data",
                "subscribers": subscriber_count,
                "alert_sent": aqi is not None and aqi > 91
            })

        return {
            "status": 1,
            "message": "ทดสอบส่งอีเมลแจ้งเตือน AQI เกิน 91 สำเร็จ",
            "data": {
                "total_subscribers": total_subscribers,
                "total_locations": len(locations),
                "location_status": location_status,
                "test_time": datetime.now().isoformat(),
                "data_source": "air_quality measurement with calculated AQI from PM2.5",
                "cooldown_info": {
                    "cooldown_hours": COOLDOWN_HOURS,
                    "cache_entries": len(email_cooldown_cache)
                }
            }
        }

    except Exception as e:
        raise handle_error(e)

@notification_router.get("/locations", summary="Get available locations for notifications")
async def get_available_locations(
    db: Session = Depends(get_db)
):
    """ดึงรายการ location ที่มี node อยู่สำหรับให้เลือกรับการแจ้งเตือน"""
    try:
        locations = db.query(Nodes.location).distinct().all()
        
        result_locations = []
        for loc in locations:
            location_name = loc[0]
            
            total_nodes = db.query(Nodes).filter(Nodes.location == location_name).count()
            
            online_nodes = db.query(Nodes).filter(
                Nodes.location == location_name,
                Nodes.status == STATUS_ONLINE
            ).count()
            
            result_locations.append({
                "location": location_name,
                "display_name": f"{location_name} ({online_nodes}/{total_nodes} nodes online)",
                "total_nodes": total_nodes,
                "online_nodes": online_nodes,
                "available": online_nodes > 0
            })
        
        if not result_locations:
            return {
                "status": 0,
                "message": "ยังไม่มี location ที่พร้อมให้บริการ",
                "data": []
            }
        
        result_locations.sort(key=lambda x: x["location"])
        
        return {
            "status": 1,
            "message": "ดึงรายการ location สำเร็จ",
            "data": result_locations,
            "metadata": {
                "total_locations": len(result_locations),
                "available_locations": len([l for l in result_locations if l["available"]])
            }
        }
    except Exception as e:
        raise handle_error(e)

@notification_router.post("/subscribe", summary="Subscribe to email notifications")
async def subscribe_notification(
    request: NotificationRequest,
    background_tasks: BackgroundTasks,
    db: Session = Depends(get_db)
):
    """สมัครรับการแจ้งเตือนทางอีเมล"""
    try:
        if not request.location or request.location.strip() == "":
            raise CustomHTTPException(
                status_code=400,
                message="กรุณาเลือกพื้นที่สำหรับรับการแจ้งเตือน"
            )
        
        if not validate_location(request.location, db):
            available_locations = db.query(Nodes.location).distinct().all()
            location_list = [loc[0] for loc in available_locations]
            
            raise CustomHTTPException(
                status_code=400,
                message=f"ไม่พบ node ใน location: {request.location}. พื้นที่ที่มี: {', '.join(location_list)}"
            )
        
        existing_notification = db.query(Notification).filter(
            Notification.email == request.email
        ).first()

        is_new_subscription = False

        if existing_notification:
            if existing_notification.is_active:
                if existing_notification.location != request.location:
                    existing_notification.location = request.location
                    existing_notification.updated_at = datetime.utcnow()
                    db.commit()
                    db.refresh(existing_notification)
                    
                    return {
                        "status": 1,
                        "message": f"อีเมล {request.email} มีในระบบแล้ว - อัปเดต location เป็น {request.location} แล้ว",
                        "data": {
                            "email_id": existing_notification.email_id,
                            "email": existing_notification.email,
                            "is_active": existing_notification.is_active,
                            "location": existing_notification.location,
                            "updated_at": existing_notification.updated_at.isoformat() if existing_notification.updated_at else None,
                            "action": "location_updated",
                            "previous_location": "มีการเปลี่ยนแปลง location"
                        }
                    }
                else:
                    return {
                        "status": 1,
                        "message": f"อีเมล {request.email} ได้สมัครรับการแจ้งเตือนสำหรับ {request.location} แล้ว",
                        "data": {
                            "email_id": existing_notification.email_id,
                            "email": existing_notification.email,
                            "is_active": existing_notification.is_active,
                            "location": existing_notification.location,
                            "created_at": existing_notification.created_at.isoformat() if existing_notification.created_at else None,
                            "action": "already_subscribed",
                            "note": "อีเมลนี้มีในฐานข้อมูลแล้วและกำลังใช้งานอยู่"
                        }
                    }
            else:
                existing_notification.is_active = True
                existing_notification.location = request.location
                existing_notification.updated_at = datetime.utcnow()
                db.commit()
                db.refresh(existing_notification)
                is_new_subscription = True
                
                response_data = {
                    "status": 1,
                    "message": f"อีเมล {request.email} มีในระบบแล้ว - เปิดใช้งานการแจ้งเตือนทางอีเมลแล้ว",
                    "data": {
                        "email_id": existing_notification.email_id,
                        "email": existing_notification.email,
                        "is_active": existing_notification.is_active,
                        "location": existing_notification.location,
                        "updated_at": existing_notification.updated_at.isoformat() if existing_notification.updated_at else None,
                        "action": "reactivated",
                        "note": "อีเมลนี้เคยสมัครแล้วแต่ถูกปิดการใช้งาน ตอนนี้เปิดใช้งานใหม่แล้ว"
                    }
                }
        else:
            new_notification = Notification(
                email=request.email,
                location=request.location,
                is_active=True
            )

            db.add(new_notification)
            db.commit()
            db.refresh(new_notification)
            is_new_subscription = True

            response_data = {
                "status": 1,
                "message": f"สมัครรับการแจ้งเตือนทางอีเมลสำเร็จสำหรับ {request.email}",
                "data": {
                    "email_id": new_notification.email_id,
                    "email": new_notification.email,
                    "is_active": new_notification.is_active,
                    "location": new_notification.location,
                    "created_at": new_notification.created_at.isoformat() if new_notification.created_at else None,
                    "action": "new_subscription",
                    "note": "อีเมลใหม่ - สมัครสำเร็จ"
                }
            }

        if is_new_subscription:
            background_tasks.add_task(send_welcome_email, request.email, request.location)
            response_data["message"] += " - จะได้รับอีเมลยืนยันภายใน 5 นาที"
            response_data["data"]["welcome_email"] = "กำลังส่งอีเมลยืนยัน"

        return response_data

    except CustomHTTPException:
        raise
    except Exception as e:
        db.rollback()
        raise handle_error(e)

@notification_router.get("/subscribers/{location}", summary="Get subscribers by location")
async def get_subscribers_by_location(
    location: str,
    db: Session = Depends(get_db)
):
    """ดึงรายการผู้สมัครรับการแจ้งเตือนตาม location (สำหรับ admin)"""
    try:
        subscribers = db.query(Notification).filter(
            Notification.location == location,
            Notification.is_active == True
        ).all()
        
        subscriber_list = [{
            "email_id": sub.email_id,
            "email": sub.email,
            "location": sub.location,
            "created_at": sub.created_at.isoformat() if sub.created_at else None
        } for sub in subscribers]
        
        return {
            "status": 1,
            "message": f"ดึงรายการผู้สมัครใน {location} สำเร็จ",
            "data": subscriber_list,
            "metadata": {
                "location": location,
                "total_subscribers": len(subscriber_list)
            }
        }
    except Exception as e:
        raise handle_error(e)

@notification_router.post("/test-notification", summary="Test send notification email")
async def test_notification(
    request: NotificationRequest,
    db: Session = Depends(get_db)
):
    """ทดสอบส่งอีเมลแจ้งเตือนไปยังอีเมลที่ระบุ"""
    try:
        if not validate_location(request.location, db):
            try:
                available_locations = db.query(Nodes.location).distinct().all()
                location_list = [loc[0] for loc in available_locations if loc[0]]
                
                raise CustomHTTPException(
                    status_code=400,
                    message=f"ไม่พบ node ใน location: {request.location}. พื้นที่ที่มี: {', '.join(location_list)}"
                )
            except Exception as loc_error:
                print(f"Error getting locations: {loc_error}")
                raise CustomHTTPException(
                    status_code=400,
                    message=f"ไม่พบ node ใน location: {request.location}"
                )
        
        # ดึงข้อมูลล่าสุดของ location
        latest_data = get_latest_data_for_location(request.location, db)
                
        if latest_data is None:
            raise CustomHTTPException(
                status_code=404,
                message=f"ไม่พบข้อมูลคุณภาพอากาศสำหรับ {request.location}"
            )
        
        if not isinstance(latest_data, dict) or not latest_data:
            raise CustomHTTPException(
                status_code=500,
                message="ข้อมูลคุณภาพอากาศไม่ถูกต้อง"
            )
        
        try:
            success = send_daily_aqi_email(request.email, request.location, latest_data)
            
            if not success:
                raise CustomHTTPException(
                    status_code=500,
                    message="เกิดข้อผิดพลาดในการส่งอีเมล - ฟังก์ชันส่งอีเมลคืนค่า False"
                )
                
        except Exception as email_error:
            print(f"Email sending error: {email_error}")
            raise CustomHTTPException(
                status_code=500,
                message=f"เกิดข้อผิดพลาดในการส่งอีเมล: {str(email_error)}"
            )
        
        return {
            "status": 1,
            "message": f"ส่งอีเมลทดสอบไปยัง {request.email} สำเร็จ",
            "data": {
                "email": request.email,
                "location": request.location,
                "data_sent": latest_data,
                "pm25_value": latest_data.get("PM2_5"),
                "calculated_aqi": latest_data.get("AQI"),
                "calculation_method": "AQI calculated from PM2.5 using US EPA standards",
                "timestamp": datetime.now().isoformat(),
                "note": "Test notification bypasses cooldown system"
            }
        }
            
    except CustomHTTPException:
        raise
    except Exception as e:
        print(f"Unexpected error in test_notification: {str(e)}")
        import traceback
        traceback.print_exc()
        
        raise CustomHTTPException(
            status_code=500,
            message=f"เกิดข้อผิดพลาดในระบบ: {str(e)}"
        )

@notification_router.get("/scheduler/status", summary="ดูสถานะ Email Scheduler")
async def get_email_scheduler_status():
    """ดูสถานะการทำงานของ Email Scheduler"""
    try:
        from api.email_service import email_scheduler
        status = email_scheduler.get_status()
        
        status["cooldown_info"] = {
            "cooldown_hours": COOLDOWN_HOURS,
            "cache_entries": len(email_cooldown_cache),
            "features": [
                "3-hour cooldown between emails",
                "Level change exception (bypasses cooldown)", 
                "Memory-based cache system",
                "AQI calculated from PM2.5"
            ]
        }
        
        return {
            "status": 1,
            "message": "ดึงสถานะ Email Scheduler สำเร็จ",
            "data": status
        }
        
    except Exception as e:
        raise handle_error(e)

@notification_router.delete("/unsubscribe/{email}", summary="ยกเลิกการสมัครรับแจ้งเตือน")
async def unsubscribe_notification(
    email: str,
    db: Session = Depends(get_db)
):
    """ยกเลิกการสมัครรับแจ้งเตือน (ปิดการใช้งาน)"""
    try:
        notification = db.query(Notification).filter(
            Notification.email == email
        ).first()
        
        if not notification:
            return {
                "status": 0,
                "message": f"ไม่พบการสมัครรับแจ้งเตือนสำหรับอีเมล {email}",
                "data": {}
            }
        
        if not notification.is_active:
            return {
                "status": 1,
                "message": f"อีเมล {email} ได้ยกเลิกการสมัครแล้ว",
                "data": {
                    "email": notification.email,
                    "location": notification.location,
                    "is_active": notification.is_active
                }
            }
        
        notification.is_active = False
        notification.updated_at = datetime.utcnow()
        
        db.commit()
        db.refresh(notification)
        
        return {
            "status": 1,
            "message": f"ยกเลิกการสมัครรับแจ้งเตือนสำหรับ {email} แล้ว",
            "data": {
                "email": notification.email,
                "location": notification.location,
                "is_active": notification.is_active
            }
        }
         
    except Exception as e:
        db.rollback()
        return {
            "status": 0,
            "message": f"เกิดข้อผิดพลาด: {str(e)}",
            "data": {}
        }
