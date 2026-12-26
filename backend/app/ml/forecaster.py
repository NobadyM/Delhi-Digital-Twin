from datetime import datetime, timezone, timedelta
from typing import List
from app.models import Observation, Forecast

# Transparent persistence baseline; not a trained or Baramati-calibrated forecasting model.
HORIZONS=[6,12,24,48]
def generate_forecasts_for_observation(obs: Observation) -> List[Forecast]:
    if obs.aqi is None:
        return []
    base=obs.observation_timestamp
    if base.tzinfo is None:
        base=base.replace(tzinfo=timezone.utc)
    result=[]
    for horizon in HORIZONS:
        uncertainty=min(0.10+horizon/48*0.20,0.30)
        result.append(Forecast(station_name=obs.station_name,generation_timestamp=datetime.now(timezone.utc),target_timestamp=base+timedelta(hours=horizon),forecast_horizon_hours=horizon,predicted_aqi=int(obs.aqi),predicted_pm25=round(obs.pm25,1) if obs.pm25 is not None else None,predicted_pm10=round(obs.pm10,1) if obs.pm10 is not None else None,predicted_pollutants={"PM2.5":obs.pm25,"PM10":obs.pm10,"NO2":obs.no2,"SO2":obs.so2,"CO":obs.co,"O3":obs.o3},model_version="persistence_baseline_v1.0",cutoff_timestamp=base,confidence_lower=round(max(0,obs.aqi*(1-uncertainty)),1),confidence_upper=round(obs.aqi*(1+uncertainty),1)))
    return result
