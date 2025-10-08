from fastapi import APIRouter, HTTPException, Depends, Header
from pydantic import BaseModel
from influxdb_client import InfluxDBClient, Point
from influxdb_client.client.write_api import SYNCHRONOUS
from sqlalchemy.orm import Session
import pytz
import os
from dotenv import load_dotenv
from typing import Optional
import logging
from datetime import timezone, timedelta

# from models import *
# from database import *

from api.models import *
from api.database import *

load_dotenv()

INFLUXDB_URL = os.getenv("INFLUXDB_URL")
INFLUXDB_TOKEN = os.getenv("INFLUXDB_TOKEN")
INFLUXDB_ORG = os.getenv("INFLUXDB_ORG")
INFLUXDB_BUCKET = os.getenv("INFLUXDB_BUCKET")


write_client = InfluxDBClient(url=INFLUXDB_URL, token=INFLUXDB_TOKEN, org=INFLUXDB_ORG)
write_api = write_client.write_api(write_options=SYNCHRONOUS)
query_api = write_client.query_api()

logger = logging.getLogger(__name__)

aqi_router = APIRouter(prefix="/aqi", tags=["AQI - Air Quality Index"])

class AirQualityData(BaseModel):
    PM1: float
    PM2_5: float
    PM4: float
    PM10: float
    CO2: float
    temperature: float
    humidity: float

async def verify_node_token(
    node_name: Optional[str] = None,
    node_token: Optional[str] = Header(None, alias="X-Node-Token"),
    db: Session = Depends(get_db)
):
    """ตรวจสอบ node token (โดยจะค้นหาจาก node_name หรือจาก token อย่างเดียวก็ได้)"""
    if not node_token:
        raise HTTPException(
            status_code=401,
            detail={"status": 0, "message": "Node token is required", "data": {}}
        )

    try:
        if node_name:
            node = db.query(Nodes).filter(Nodes.node_name == node_name).first()
        else:
            node = db.query(Nodes).filter(Nodes.node_token == node_token).first()
        if not node:
            raise HTTPException(
                status_code=404,
                detail={"status": 0, "message": "Node not found or invalid token", "data": {}}
            )

        if node_name and node.node_token != node_token:
            raise HTTPException(
                status_code=403,
                detail={"status": 0, "message": "Invalid node token", "data": {}}
            )
        
        return node

    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail={"status": 0, "message": f"Token verification error: {str(e)}", "data": {}}
        )

async def verify_node_access(
    node_name: str,
    user_id: int,
    db: Session = Depends(get_db)
):
    """ตรวจสอบว่าผู้ใช้มีสิทธิ์เข้าถึงข้อมูลของ node นี้"""
    node = db.query(Nodes).filter(
        Nodes.node_name == node_name,
        Nodes.user_id == user_id
    ).first()
    
    if not node:
        raise HTTPException(
            status_code=403,
            detail={"status": 0, "message": "Access denied to this node", "data": {}}
        )
    
    return node

def clean_sensor_value(value, field_name):
    """ทำความสะอาดค่า sensor ตาม field type"""
    limits = {
        "PM1": {"min": 0, "max": 1000},
        "PM2_5": {"min": 0, "max": 1000}, 
        "PM4": {"min": 0, "max": 1000},
        "PM10": {"min": 0, "max": 1000},
        "CO2": {"min": 300, "max": 40000},
        "temperature": {"min": -20, "max": 60},
        "humidity": {"min": 0, "max": 100},
        "AQI": {"min": 0, "max": 500}
    }
    
    if value is None or not isinstance(value, (int, float)):
        return 0.0
    
    if str(value).lower() in ['nan', 'inf', '-inf']:
        return 0.0
    
    if field_name in limits:
        field_limits = limits[field_name]
        if value < field_limits["min"] or value > field_limits["max"]:
            return 0.0
    
    return round(float(value), 2)

async def process_aggregated_query(query: str, period: str, node_name: str):
    """ฟังก์ชันสำหรับประมวลผลข้อมูล query"""
    try:
        result = query_api.query(org=INFLUXDB_ORG, query=query)
        data = []
        
        for table in result:
            for record in table.records:
                field = record.values.get("_field", "")
                value = record.values.get("_value", 0)

                clean_value = clean_sensor_value(value, field)
                
                data_point = {
                    "field": field,
                    "value": clean_value,
                    "timestamp": record.values.get("_time", "").astimezone(pytz.timezone("Asia/Bangkok")).isoformat()
                }
                data.append(data_point)
        
        if not data:
            raise HTTPException(
                status_code=404,
                detail={
                    "status": 0,
                    "message": f"ไม่พบข้อมูลสำหรับช่วงเวลา {period}",
                    "data": {}
                }
            )

        return {
            "status": 1,
            "message": f"ดึงข้อมูล {period} สำเร็จ",
            "data": data,
            "metadata": {
                "node_name": node_name,
                "period": period,
                "count": len(data),
                "timezone": "Asia/Bangkok"
            }
        }
    except HTTPException as he:
        raise he
    except Exception as e:
        raise HTTPException(
            status_code=500,
            detail={
                "status": 0,
                "message": f"เกิดข้อผิดพลาดในการดึงข้อมูล: {str(e)}",
                "data": {}
            }
        )

def handle_query_error(e: Exception):
    """ฟังก์ชันจัดการ error"""
    if isinstance(e, HTTPException):
        raise e
    raise HTTPException(
        status_code=500,
        detail={
            "status": 0,
            "message": f"เกิดข้อผิดพลาด: {str(e)}",
            "data": {}
        }
    )

@aqi_router.post("/", summary="Submit Air Quality Data (Token Only)")
async def submit_air_quality_data(
    data: AirQualityData,
    node_token: str = Header(..., alias="X-Node-Token"),
    db: Session = Depends(get_db)
):
    """Submit air quality data to InfluxDB. Node name is derived from token."""
    try:
        node = await verify_node_token(node_token=node_token, db=db)
        if not node:
            logger.error(f"Node verification failed by token.")
            raise HTTPException(
                status_code=401,
                detail={"status": 0, "message": "Invalid node token", "data": {}}
            )
        node_name = node.node_name

        try:
            cleaned_data = {
                "PM1": clean_sensor_value(data.PM1, "PM1"),
                "PM2_5": clean_sensor_value(data.PM2_5, "PM2_5"),
                "PM4": clean_sensor_value(data.PM4, "PM4"),
                "PM10": clean_sensor_value(data.PM10, "PM10"),
                "CO2": clean_sensor_value(data.CO2, "CO2"),
                "temperature": clean_sensor_value(data.temperature, "temperature"),
                "humidity": clean_sensor_value(data.humidity, "humidity")
            }

            point = (
                Point("air_quality")
                .tag("node_name", node_name)
                .field("PM1", cleaned_data["PM1"])
                .field("PM2_5", cleaned_data["PM2_5"])
                .field("PM4", cleaned_data["PM4"])
                .field("PM10", cleaned_data["PM10"])
                .field("CO2", cleaned_data["CO2"])
                .field("temperature", cleaned_data["temperature"])
                .field("humidity", cleaned_data["humidity"])
            )
            write_api.write(bucket=INFLUXDB_BUCKET, record=point)
            
            logger.info(f"Data recorded for node: {node_name}")
            return {
                "status": 1,
                "message": "Air quality data recorded successfully",
                "data": {
                    "node_name": node_name,
                    "timestamp": datetime.now().isoformat()
                }
            }

        except Exception as e:
            logger.error(f"InfluxDB write error: {str(e)}")
            raise HTTPException(
                status_code=500,
                detail={"status": 0, "message": "Failed to write data", "data": {}}
            )

    except HTTPException as he:
        raise he
    except Exception as e:
        logger.error(f"Unexpected error: {str(e)}")
        raise HTTPException(
            status_code=500,
            detail={"status": 0, "message": "Internal server error", "data": {}}
        )

@aqi_router.get("/", summary="Get Air Quality Data")
async def get_air_quality_data(
    node_name: str, 
    hours: int = 1,
    user_id: int = None,
    db: Session = Depends(get_db)
):
    """ดึงข้อมูลตามช่วงเวลาที่กำหนด (ต้องเป็นเจ้าของ node)"""
    try:
        if user_id:
            await verify_node_access(node_name, user_id, db)
        
        query = f"""
            from(bucket: "{INFLUXDB_BUCKET}")
                |> range(start: -{hours}h)
                |> filter(fn: (r) => r["_measurement"] == "air_quality")
                |> filter(fn: (r) => r["_field"] == "CO2" or 
                                   r["_field"] == "PM1" or 
                                   r["_field"] == "PM10" or 
                                   r["_field"] == "PM2_5" or 
                                   r["_field"] == "PM4" or 
                                   r["_field"] == "humidity" or 
                                   r["_field"] == "temperature")
                |> filter(fn: (r) => r["node_name"] == "{node_name}")
                |> aggregateWindow(every: {hours}h, fn: mean, createEmpty: false)
                |> yield(name: "mean")
        """
        return await process_aggregated_query(query, f"{hours}h", node_name)
    except Exception as e:
        raise handle_query_error(e)

@aqi_router.get("/months/{node_name}", summary="Get months that have data")
async def get_months_with_data(
    node_name: str,
    db: Session = Depends(get_db)
):
    """
    แสดงรายชื่อเดือน (yyyy-mm) ที่มีข้อมูล air_quality ของ node_name นี้ใน InfluxDB
    """
    try:
        query = f'''
            from(bucket: "{INFLUXDB_BUCKET}")
              |> range(start: -2y)
              |> filter(fn: (r) => r["_measurement"] == "air_quality")
              |> filter(fn: (r) => r["node_name"] == "{node_name}")
              |> sample(n: 500)
              |> keep(columns: ["_time"])
              |> sort(columns: ["_time"])
        '''
        
        result = query_api.query(org=INFLUXDB_ORG, query=query)
        months_set = set()
        
        for table in result:
            for record in table.records:
                time_value = record.get_time()
                if time_value:
                    month_str = time_value.strftime("%Y-%m")
                    months_set.add(month_str)

        months = sorted(list(months_set))
        
        return {
            "status": 1,
            "message": "ดึงเดือนที่มีข้อมูลสำเร็จ",
            "data": months,
            "metadata": {
                "node_name": node_name,
                "total_months": len(months),
                "optimized": True
            }
        }
        
    except Exception as e:
        raise handle_query_error(e)

@aqi_router.get("/daily/{node_name}/{month}", summary="Get daily summary air quality data for a node by month")
async def get_daily_summary_24h(
    node_name: str,
    month: str,
    db: Session = Depends(get_db)
):
    """
    ดึงข้อมูลสรุป air_quality รายวัน (AirQualitySummary24h) ของ node_name ตามเดือน (month: yyyy-mm)
    """
    try:
        from datetime import datetime, timedelta
        year, mon = map(int, month.split('-'))
        start_date = datetime(year, mon, 1)
        if mon == 12:
            end_date = datetime(year + 1, 1, 1) - timedelta(seconds=1)
        else:
            end_date = datetime(year, mon + 1, 1) - timedelta(seconds=1)

        query = f'''
            from(bucket: "{INFLUXDB_BUCKET}")
              |> range(start: {start_date.isoformat()}Z, stop: {end_date.isoformat()}Z)
              |> filter(fn: (r) => r["_measurement"] == "AirQualitySummary24h")
              |> filter(fn: (r) => r["node_name"] == "{node_name}")
        '''
        result = query_api.query(org=INFLUXDB_ORG, query=query)
        
        daily_data = {}
        for table in result:
            for record in table.records:
                date_str = record.get_time().strftime("%Y-%m-%d")
                field = record.values.get("_field")
                value = record.values.get("_value")
                
                if date_str not in daily_data:
                    daily_data[date_str] = {"date": date_str}
                
                if value is not None and isinstance(value, (int, float)):
                    if str(value).lower() in ['nan', 'inf', '-inf'] or value < 0:
                        daily_data[date_str][field] = 0.0
                    else:
                        daily_data[date_str][field] = round(float(value), 2)
                else:
                    daily_data[date_str][field] = 0.0
        
        data = []
        for date_str in sorted(daily_data.keys()):
            day_record = daily_data[date_str]
            data.append({
                "date": day_record.get("date"),
                "AQI": day_record.get("AQI", 0.0),
                "PM1": day_record.get("PM1", 0.0),
                "PM2_5": day_record.get("PM2_5", 0.0),
                "PM4": day_record.get("PM4", 0.0),
                "PM10": day_record.get("PM10", 0.0),
                "CO2": day_record.get("CO2", 0.0),
                "temperature": day_record.get("temperature", 0.0),
                "humidity": day_record.get("humidity", 0.0),
            })
        
        return {
            "status": 1,
            "message": "ดึงข้อมูลสรุปรายวันสำเร็จ",
            "data": data,
            "metadata": {
                "node_name": node_name,
                "month": month,
                "total_days": len(data)
            }
        }
    except Exception as e:
        raise handle_query_error(e)

@aqi_router.get("/hourly/{node_name}/{date}", summary="Get hourly air quality data for a node by date")
async def get_hourly_summary(
    node_name: str,
    date: str,
    db: Session = Depends(get_db)
):
    """
    ดึงข้อมูลสรุป air_quality รายชั่วโมง (AirQualitySummary) ของ node_name ตามวันที่ (date: yyyy-mm-dd)
    """
    try:
        from datetime import datetime, timedelta
        date_obj = datetime.strptime(date, "%Y-%m-%d")
        start_date = date_obj
        end_date = date_obj.replace(hour=23, minute=59, second=59)

        query = f'''
            from(bucket: "{INFLUXDB_BUCKET}")
              |> range(start: {start_date.isoformat()}Z, stop: {end_date.isoformat()}Z)
              |> filter(fn: (r) => r["_measurement"] == "AirQualitySummary")
              |> filter(fn: (r) => r["node_name"] == "{node_name}")
        '''
        result = query_api.query(org=INFLUXDB_ORG, query=query)
        
        hourly_data = {}
        for table in result:
            for record in table.records:
                time_obj = record.get_time()
                hour_str = time_obj.strftime("%H:%M")
                datetime_str = time_obj.strftime("%Y-%m-%d %H:%M:%S")
                field = record.values.get("_field")
                value = record.values.get("_value")
                
                if hour_str not in hourly_data:
                    hourly_data[hour_str] = {
                        "time": hour_str,
                        "datetime": datetime_str
                    }
                
                if value is not None and isinstance(value, (int, float)):
                    if str(value).lower() in ['nan', 'inf', '-inf'] or value < 0:
                        hourly_data[hour_str][field] = 0.0
                    else:
                        hourly_data[hour_str][field] = round(float(value), 2)
                else:
                    hourly_data[hour_str][field] = 0.0
        
        data = []
        for hour_str in sorted(hourly_data.keys()):
            hour_record = hourly_data[hour_str]
            data.append({
                "time": hour_record.get("time"),
                "datetime": hour_record.get("datetime"),
                "AQI": hour_record.get("AQI", 0.0),
                "PM1": hour_record.get("PM1", 0.0),
                "PM2_5": hour_record.get("PM2_5", 0.0),
                "PM4": hour_record.get("PM4", 0.0),
                "PM10": hour_record.get("PM10", 0.0),
                "CO2": hour_record.get("CO2", 0.0),
                "temperature": hour_record.get("temperature", 0.0),
                "humidity": hour_record.get("humidity", 0.0),
            })
        
        return {
            "status": 1,
            "message": "ดึงข้อมูลสรุปรายชั่วโมงสำเร็จ",
            "data": data,
            "metadata": {
                "node_name": node_name,
                "date": date,
                "total_hours": len(data)
            }
        }
    except ValueError:
        raise HTTPException(
            status_code=400,
            detail={"status": 0, "message": "รูปแบบวันที่ไม่ถูกต้อง ใช้ YYYY-MM-DD", "data": {}}
        )
    except Exception as e:
        raise handle_query_error(e)

@aqi_router.get("/graph/{node_name}/{time_range}", summary="Get graph data by time range")
async def get_graph_data(
    node_name: str,
    time_range: str,
    data_type: str = "AQI",
    db: Session = Depends(get_db)
):
    """
    ดึงข้อมูลสำหรับแสดงกราฟตาม time range ที่กำหนด
    - time_range: "24h" (24 ชั่วโมง), "7d" (7 วัน), "30d" (30 วัน)
    - data_type: ประเภทข้อมูลที่ต้องการ (AQI, PM1, PM2_5, PM4, PM10, CO2, temperature, humidity)
    """
    try:
        valid_time_ranges = ["24h", "7d", "30d"]
        if time_range not in valid_time_ranges:
            raise HTTPException(
                status_code=400,
                detail={"status": 0, "message": f"time_range ต้องเป็น {valid_time_ranges}", "data": {}}
            )
        
        valid_data_types = ["AQI", "PM1", "PM2_5", "PM4", "PM10", "CO2", "temperature", "humidity"]
        if data_type not in valid_data_types:
            raise HTTPException(
                status_code=400,
                detail={"status": 0, "message": f"data_type ต้องเป็น {valid_data_types}", "data": {}}
            )

        if time_range == "24h":
            window = "1h"
            measurement = "AirQualitySummary"
        elif time_range == "7d":
            window = "1d"
            measurement = "AirQualitySummary24h"
        else:
            window = "1d"
            measurement = "AirQualitySummary24h"

        query = f'''
            from(bucket: "{INFLUXDB_BUCKET}")
              |> range(start: -{time_range})
              |> filter(fn: (r) => r["_measurement"] == "{measurement}")
              |> filter(fn: (r) => r["node_name"] == "{node_name}")
              |> filter(fn: (r) => r["_field"] == "{data_type}")
              |> aggregateWindow(every: {window}, fn: mean, createEmpty: false)
              |> sort(columns: ["_time"])
        '''
        
        result = query_api.query(org=INFLUXDB_ORG, query=query)
        
        graph_data = []
        for table in result:
            for record in table.records:
                time_obj = record.get_time()
                value = record.values.get("_value")
                
                if value is not None and isinstance(value, (int, float)):
                    if str(value).lower() in ['nan', 'inf', '-inf'] or value < 0:
                        clean_value = 0.0
                    else:
                        clean_value = round(float(value), 2)
                else:
                    clean_value = 0.0
                
                if time_range == "24h":
                    time_label = time_obj.strftime("%H:%M")
                    datetime_str = time_obj.strftime("%Y-%m-%d %H:%M:%S")
                else:
                    time_label = time_obj.strftime("%m-%d")
                    datetime_str = time_obj.strftime("%Y-%m-%d")
                
                graph_data.append({
                    "time": time_label,
                    "datetime": datetime_str,
                    "value": clean_value,
                    "timestamp": time_obj.isoformat()
                })
        
        values = [point["value"] for point in graph_data if point["value"] > 0]
        stats = {}
        if values:
            stats = {
                "min": round(min(values), 2),
                "max": round(max(values), 2),
                "avg": round(sum(values) / len(values), 2),
                "count": len(values)
            }
        else:
            stats = {"min": 0, "max": 0, "avg": 0, "count": 0}
        
        return {
            "status": 1,
            "message": f"ดึงข้อมูลกราฟ {data_type} สำหรับ {time_range} สำเร็จ",
            "data": graph_data,
            "metadata": {
                "node_name": node_name,
                "time_range": time_range,
                "data_type": data_type,
                "window": window,
                "measurement": measurement,
                "total_points": len(graph_data),
                "statistics": stats
            }
        }
        
    except HTTPException as he:
        raise he
    except Exception as e:
        raise handle_query_error(e)

@aqi_router.get("/latest/{node_name}", summary="Get Latest Air Quality Reading")
async def get_latest_air_quality(
    node_name: str,
    db: Session = Depends(get_db)
):
    """ดึงข้อมูลคุณภาพอากาศล่าสุดของ node"""
    try:
        query = f"""
            from(bucket: "{INFLUXDB_BUCKET}")
                |> range(start: -24h)
                |> filter(fn: (r) => r["_measurement"] == "air_quality")
                |> filter(fn: (r) => r["_field"] == "CO2" or 
                                   r["_field"] == "PM1" or 
                                   r["_field"] == "PM10" or 
                                   r["_field"] == "PM2_5" or 
                                   r["_field"] == "PM4" or 
                                   r["_field"] == "humidity" or 
                                   r["_field"] == "temperature")
                |> filter(fn: (r) => r["node_name"] == "{node_name}")
                |> last()
        """
        result = query_api.query(org=INFLUXDB_ORG, query=query)
        
        data_by_time = {}
        latest_timestamp = None
        
        for table in result:
            for record in table.records:
                timestamp = record.get_time()
                field = record.get_field()
                value = record.get_value()
                
                if value is not None and isinstance(value, (int, float)):
                    if str(value).lower() in ['nan', 'inf', '-inf'] or value < 0:
                        clean_value = 0.0
                    else:
                        clean_value = round(float(value), 2)
                else:
                    clean_value = 0.0
                
                timestamp_str = timestamp.isoformat()
                
                if timestamp_str not in data_by_time:
                    data_by_time[timestamp_str] = {
                        "timestamp": timestamp.astimezone(pytz.timezone("Asia/Bangkok")).isoformat(),
                        "datetime": timestamp.astimezone(pytz.timezone("Asia/Bangkok")).strftime("%Y-%m-%d %H:%M:%S"),
                        "data": {}
                    }
                
                data_by_time[timestamp_str]["data"][field] = clean_value
                
                if latest_timestamp is None or timestamp > latest_timestamp:
                    latest_timestamp = timestamp
        
        if not data_by_time:
            raise HTTPException(
                status_code=404,
                detail={"status": 0, "message": "ไม่พบข้อมูลล่าสุด", "data": {}}
            )
        
        latest_data_key = latest_timestamp.isoformat()
        latest_reading = data_by_time[latest_data_key]
        
        formatted_data = {
            "timestamp": latest_reading["timestamp"],
            "datetime": latest_reading["datetime"],
            "PM1": latest_reading["data"].get("PM1", 0.0),
            "PM2_5": latest_reading["data"].get("PM2_5", 0.0),
            "PM4": latest_reading["data"].get("PM4", 0.0),
            "PM10": latest_reading["data"].get("PM10", 0.0),
            "CO2": latest_reading["data"].get("CO2", 0.0),
            "temperature": latest_reading["data"].get("temperature", 0.0),
            "humidity": latest_reading["data"].get("humidity", 0.0)
        }
        
        return {
            "status": 1,
            "message": "ดึงข้อมูลล่าสุดสำเร็จ",
            "data": formatted_data,
            "metadata": {
                "node_name": node_name,
                "timezone": "Asia/Bangkok",
                "fields_count": len([v for v in formatted_data.values() if isinstance(v, (int, float)) and v > 0])
            }
        }
        
    except HTTPException as he:
        raise he
    except Exception as e:
        raise handle_query_error(e)

@aqi_router.get("/range/{node_name}", summary="Get air quality data by custom date range")
async def get_air_quality_data_by_range(
    node_name: str,
    start_date: str,
    end_date: str,
    data_type: str = "all",
    time_unit: str = "auto",
    db: Session = Depends(get_db)
):
    try:
        from datetime import datetime, timedelta
        
        try:
            start_dt = datetime.strptime(start_date, "%Y-%m-%d")
            end_dt = datetime.strptime(end_date, "%Y-%m-%d")
        except ValueError:
            raise HTTPException(
                status_code=400,
                detail={
                    "status": 0, 
                    "message": "รูปแบบวันที่ไม่ถูกต้อง กรุณาใช้รูปแบบ YYYY-MM-DD", 
                    "data": {},
                    "error_code": "INVALID_DATE_FORMAT"
                }
            )
        
        if start_dt > end_dt:
            raise HTTPException(
                status_code=400,
                detail={
                    "status": 0, 
                    "message": "วันที่เริ่มต้นต้องไม่เกินวันที่สิ้นสุด กรุณาตรวจสอบวันที่อีกครั้ง", 
                    "data": {},
                    "error_code": "INVALID_DATE_RANGE"
                }
            )
        
        if start_dt == end_dt:
            raise HTTPException(
                status_code=400,
                detail={
                    "status": 0, 
                    "message": "วันที่เริ่มต้นและวันที่สิ้นสุดต้องไม่เป็นวันเดียวกัน กรุณาเลือกช่วงเวลาอย่างน้อย 2 วัน", 
                    "data": {
                        "start_date": start_date,
                        "end_date": end_date,
                        "suggestion": "ลองเปลี่ยนเป็นช่วงวันที่ต่างกัน เช่น 2025-09-30 ถึง 2025-10-01"
                    },
                    "error_code": "SAME_DATE_RANGE"
                }
            )
        
        date_diff = (end_dt - start_dt).days + 1
        
        valid_time_units = ["auto", "hour", "day"]
        if time_unit not in valid_time_units:
            raise HTTPException(
                status_code=400,
                detail={
                    "status": 0, 
                    "message": f"time_unit ไม่ถูกต้อง กรุณาเลือกจาก: {', '.join(valid_time_units)}", 
                    "data": {
                        "valid_time_units": valid_time_units,
                        "received": time_unit,
                        "usage": "auto=เลือกอัตโนมัติ, hour=แสดงรายชั่วโมง, day=แสดงรายวัน"
                    },
                    "error_code": "INVALID_TIME_UNIT"
                }
            )
        
        performance_warnings = []
        if date_diff > 365:
            performance_warnings.append("ช่วงเวลาที่เลือกมากกว่า 1 ปี อาจส่งผลต่อประสิทธิภาพ")
        elif date_diff > 90:
            performance_warnings.append("ช่วงเวลาที่เลือกมากกว่า 3 เดือน อาจใช้เวลาในการประมวลผลนานขึ้น")
        
        valid_data_types = ["all", "AQI", "PM1", "PM2_5", "PM4", "PM10", "CO2", "temperature", "humidity"]
        
        if data_type == "all":
            selected_types = ["AQI", "PM1", "PM2_5", "PM4", "PM10", "CO2", "temperature", "humidity"]
        else:
            selected_types = [dt.strip() for dt in data_type.split(",")]
            
        invalid_types = [dt for dt in selected_types if dt not in valid_data_types]
        if invalid_types:
            raise HTTPException(
                status_code=400,
                detail={
                    "status": 0, 
                    "message": f"ประเภทข้อมูลไม่ถูกต้อง: {', '.join(invalid_types)} กรุณาเลือกจาก: {', '.join(valid_data_types)}", 
                    "data": {
                        "valid_data_types": valid_data_types,
                        "invalid_types": invalid_types,
                        "received": data_type,
                        "usage": "ใช้เครื่องหมายจุลภาคคั่นสำหรับหลายค่า เช่น PM2_5,CO2,temperature"
                    },
                    "error_code": "INVALID_DATA_TYPE"
                }
            )
        
        if time_unit == "day":
            extended_start = start_dt.replace(hour=0, minute=0, second=0) - timedelta(days=1)
            extended_end = end_dt.replace(hour=23, minute=59, second=59) + timedelta(days=1)
            
            start_dt_utc = pytz.UTC.localize(extended_start)
            end_dt_utc = pytz.UTC.localize(extended_end)
            
            measurement = "AirQualitySummary24h"
            aggregation = "1d"
            time_format = "%m-%d"
            datetime_format = "%Y-%m-%d"
            unit_display = "รายวัน"
        else:
            bangkok_tz = timezone(timedelta(hours=7))
            start_dt_bangkok = start_dt.replace(hour=0, minute=0, second=0, tzinfo=bangkok_tz)
            end_dt_bangkok = end_dt.replace(hour=23, minute=59, second=59, tzinfo=bangkok_tz)
            start_dt_utc = start_dt_bangkok.astimezone(pytz.UTC)
            end_dt_utc = end_dt_bangkok.astimezone(pytz.UTC)

        if time_unit == "hour":
            measurement = "AirQualitySummary"
            aggregation = "1h"
            time_format = "%H:%M"
            datetime_format = "%Y-%m-%d %H:%M:%S"
            unit_display = "รายชั่วโมง"
        elif time_unit == "day":
            measurement = "AirQualitySummary24h"
            aggregation = "1d"
            time_format = "%m-%d"
            datetime_format = "%Y-%m-%d"
            unit_display = "รายวัน"
        else:
            if date_diff == 1:
                measurement = "AirQualitySummary"
                aggregation = "1h"
                time_format = "%H:%M"
                datetime_format = "%Y-%m-%d %H:%M:%S"
                unit_display = "รายชั่วโมง (อัตโนมัติ)"
            elif date_diff <= 7:
                measurement = "AirQualitySummary"
                aggregation = "4h"
                time_format = "%m-%d %H:%M"
                datetime_format = "%Y-%m-%d %H:%M:%S"
                unit_display = "ทุก 4 ชั่วโมง (อัตโนมัติ)"
            elif date_diff <= 30:
                measurement = "AirQualitySummary24h"
                aggregation = "1d"
                time_format = "%m-%d"
                datetime_format = "%Y-%m-%d"
                unit_display = "รายวัน (อัตโนมัติ)"
            elif date_diff <= 90:
                measurement = "AirQualitySummary24h"
                aggregation = "1d"
                time_format = "%m-%d"
                datetime_format = "%Y-%m-%d"
                unit_display = "รายวัน (อัตโนมัติ)"
            else:
                measurement = "AirQualitySummary24h"
                aggregation = "3d"
                time_format = "%m-%d"
                datetime_format = "%Y-%m-%d"
                unit_display = "ทุก 3 วัน (อัตโนมัติ)"
        
        if time_unit == "hour" and date_diff > 7:
            performance_warnings.append(f"การแสดงรายชั่วโมงสำหรับ {date_diff} วัน อาจมีข้อมูลจำนวนมาก")
        
        if data_type == "all":
            if "Summary" in measurement:
                fields_filter = '''r["_field"] == "AQI" or r["_field"] == "CO2" or r["_field"] == "PM1" or r["_field"] == "PM10" or r["_field"] == "PM2_5" or r["_field"] == "PM4" or r["_field"] == "humidity" or r["_field"] == "temperature"'''
            else:
                fields_filter = '''r["_field"] == "CO2" or r["_field"] == "PM1" or r["_field"] == "PM10" or r["_field"] == "PM2_5" or r["_field"] == "PM4" or r["_field"] == "humidity" or r["_field"] == "temperature"'''
        else:
            filter_conditions = [f'r["_field"] == "{field_type}"' for field_type in selected_types]
            fields_filter = " or ".join(filter_conditions)
        
        if time_unit == "hour":
            if date_diff <= 7:
                data_limit = 2000
            elif date_diff <= 30:
                data_limit = 3000
            else:
                data_limit = 5000
        elif time_unit == "day":
            data_limit = min(date_diff * 10, 2000)
        else:
            if date_diff <= 30:
                data_limit = 2000
            elif date_diff <= 90:
                data_limit = 3000
            elif date_diff <= 365:
                data_limit = 5000
            else:
                data_limit = 10000
        
        query = f'''
            from(bucket: "{INFLUXDB_BUCKET}")
              |> range(start: {start_dt_utc.isoformat()}, stop: {end_dt_utc.isoformat()})
              |> filter(fn: (r) => r["_measurement"] == "{measurement}")
              |> filter(fn: (r) => r["node_name"] == "{node_name}")
              |> filter(fn: (r) => {fields_filter})
              |> aggregateWindow(every: {aggregation}, fn: mean, createEmpty: false)
              |> sort(columns: ["_time"])
              |> limit(n: {data_limit})
        '''
        
        result = query_api.query(org=INFLUXDB_ORG, query=query)
        
        data_by_time = {}
        for table in result:
            for record in table.records:
                timestamp = record.get_time()
                field = record.get_field()
                value = record.get_value()
                
                clean_value = clean_sensor_value(value, field)
                
                if time_unit == "day":
                    bangkok_time = timestamp.astimezone(pytz.timezone("Asia/Bangkok"))
                    date_check = bangkok_time.date()
                    if date_check < start_dt.date() or date_check > end_dt.date():
                        continue
                
                timestamp_str = timestamp.isoformat()
                
                if timestamp_str not in data_by_time:
                    bangkok_time = timestamp.astimezone(pytz.timezone("Asia/Bangkok"))
                    data_by_time[timestamp_str] = {
                        "timestamp": bangkok_time.isoformat(),
                        "time": bangkok_time.strftime(time_format),
                        "datetime": bangkok_time.strftime(datetime_format),
                        "data": {}
                    }
                
                data_by_time[timestamp_str]["data"][field] = clean_value
        
        formatted_data = []
        sorted_timestamps = sorted(data_by_time.keys())
        
        if data_type == "all":
            default_values = {
                "AQI": 0.0, "PM1": 0.0, "PM2_5": 0.0, "PM4": 0.0, 
                "PM10": 0.0, "CO2": 0.0, "temperature": 0.0, "humidity": 0.0
            }
            
            for timestamp_str in sorted_timestamps:
                record = data_by_time[timestamp_str]
                data_point = {
                    "timestamp": record["timestamp"],
                    "time": record["time"],
                    "datetime": record["datetime"]
                }
                data_point.update({k: record["data"].get(k, v) for k, v in default_values.items()})
                formatted_data.append(data_point)
        else:
            for timestamp_str in sorted_timestamps:
                record = data_by_time[timestamp_str]
                data_point = {
                    "timestamp": record["timestamp"],
                    "time": record["time"],
                    "datetime": record["datetime"]
                }
                
                for field_type in selected_types:
                    data_point[field_type] = record["data"].get(field_type, 0.0)
                
                formatted_data.append(data_point)
        
        if not formatted_data:
            raise HTTPException(
                status_code=404,
                detail={
                    "status": 0, 
                    "message": f"ไม่พบข้อมูลสำหรับ {node_name} ในช่วงเวลา {start_date} ถึง {end_date}", 
                    "data": {
                        "node_name": node_name,
                        "start_date": start_date,
                        "end_date": end_date,
                        "selected_types": selected_types,
                        "time_unit": time_unit,
                        "suggestion": "ลองเปลี่ยนช่วงเวลา หรือตรวจสอบว่ามีข้อมูลในช่วงนี้ โดยใช้ /months/{node_name} เพื่อดูเดือนที่มีข้อมูล"
                    },
                    "error_code": "NO_DATA_FOUND"
                }
            )
        
        stats = {}
        if data_type != "all":
            for field_type in selected_types:
                values = [point.get(field_type, 0) for point in formatted_data if point.get(field_type, 0) > 0]
                if values:
                    stats[field_type] = {
                        "min": round(min(values), 2),
                        "max": round(max(values), 2),
                        "avg": round(sum(values) / len(values), 2),
                        "count": len(values)
                    }
                else:
                    stats[field_type] = {"min": 0, "max": 0, "avg": 0, "count": 0}
        
        metadata = {
            "node_name": node_name,
            "start_date": start_date,
            "end_date": end_date,
            "date_range_days": date_diff,
            "data_type": data_type,
            "time_unit": time_unit,
            "time_unit_display": unit_display,
            "selected_fields": selected_types,
            "measurement": measurement,
            "aggregation": aggregation,
            "total_points": len(formatted_data),
            "timezone": "Asia/Bangkok",
            "data_limit": data_limit,
            "performance_info": {
                "date_range_category": (
                    "single_day" if date_diff == 1 else
                    "week" if date_diff <= 7 else
                    "month" if date_diff <= 30 else
                    "quarter" if date_diff <= 90 else
                    "year" if date_diff <= 365 else
                    "multi_year"
                ),
                "aggregation_level": aggregation,
                "optimization_applied": date_diff > 90,
                "warnings": performance_warnings
            },
            "data_availability": {
                "check_months_endpoint": f"/aqi/months/{node_name}",
                "suggestion": "ใช้ /months/{node_name} เพื่อดูเดือนที่มีข้อมูล"
            },
            "usage_info": {
                "multiple_selection": "ใช้เครื่องหมายจุลภาคคั่นสำหรับเลือกหลายค่า เช่น PM2_5,CO2,temperature",
                "time_unit_options": {
                    "auto": "เลือกอัตโนมัติตามช่วงเวลา (แนะนำ)",
                    "hour": "แสดงรายชั่วโมง (เหมาะกับช่วงเวลาสั้น)",
                    "day": "แสดงรายวัน (เหมาะกับช่วงเวลายาว)"
                },
                "examples": [
                    "time_unit=auto (ค่าเริ่มต้น)",
                    "time_unit=hour (บังคับรายชั่วโมง)",
                    "time_unit=day (บังคับรายวัน)"
                ],
                "data_type_examples": [
                    "PM2_5",
                    "PM2_5,PM10",
                    "PM2_5,CO2,temperature,humidity",
                    "all"
                ],
                "date_range_support": "รองรับช่วงเวลาไม่จำกัด แต่ข้อมูลขนาดใหญ่อาจใช้เวลาประมวลผลนาน"
            }
        }
        
        if stats:
            metadata["statistics"] = stats
        
        success_message = f"ดึงข้อมูลช่วงเวลา {start_date} ถึง {end_date} สำเร็จ ({date_diff} วัน) แบบ{unit_display} สำหรับ {len(selected_types)} ประเภทข้อมูล"
        if performance_warnings:
            success_message += f" | คำเตือน: {', '.join(performance_warnings)}"
        
        return {
            "status": 1,
            "message": success_message,
            "data": formatted_data,
            "metadata": metadata
        }
        
    except HTTPException as he:
        raise he
    except Exception as e:
        raise handle_query_error(e)