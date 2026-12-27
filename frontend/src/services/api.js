/**
 * Baramati Digital Twin telemetry client. Open-Meteo provides US AQI.
 */
const RAW_API_BASE_URL=import.meta.env.VITE_API_BASE_URL;
const API_BASE_URL=RAW_API_BASE_URL!==undefined?RAW_API_BASE_URL:"http://127.0.0.1:8001";
export const BARAMATI_STATIONS=[
{name:"Baramati Central",latitude:18.1758,longitude:74.6038},
{name:"Baramati Railway Area",latitude:18.1537,longitude:74.5782},
{name:"Baramati MIDC",latitude:18.1970,longitude:74.6145},
{name:"Baramati Bhigwan Road",latitude:18.1506,longitude:74.5754},
{name:"Baramati Airport Area",latitude:18.2286,longitude:74.5844},
];
export function getAQIClassification(value){
 if(value==null||!Number.isFinite(Number(value)))return{category:"Unavailable",color:"#94A3B8",classKey:"unknown"};
 const aqi=Number(value);
 if(aqi<=50)return{category:"Good",color:"#32D583",classKey:"good"};
 if(aqi<=100)return{category:"Moderate",color:"#66C275",classKey:"moderate"};
 if(aqi<=150)return{category:"Unhealthy for Sensitive Groups",color:"#FFB547",classKey:"sensitive"};
 if(aqi<=200)return{category:"Unhealthy",color:"#FF8C42",classKey:"unhealthy"};
 if(aqi<=300)return{category:"Very Unhealthy",color:"#FF5263",classKey:"very-unhealthy"};
 return{category:"Hazardous",color:"#E02E49",classKey:"hazardous"};
}
function mapRecord(item,station){
 const c=item.current||{},aqi=c.us_aqi==null?null:Math.round(c.us_aqi);
 const timestamp=c.time?new Date(`${c.time}:00+05:30`).toISOString():null;
 const ageMinutes=timestamp?(Date.now()-new Date(timestamp).getTime())/60000:Infinity;
 const freshness_status=ageMinutes<=30?"LIVE":ageMinutes<=120?"DELAYED":"STALE";
 return{name:station.name,latitude:station.latitude,longitude:station.longitude,aqi,aqi_status:getAQIClassification(aqi).category,pollutants:{"PM2.5":c.pm2_5??null,PM10:c.pm10??null,NO2:c.nitrogen_dioxide??null,SO2:c.sulphur_dioxide??null,CO:c.carbon_monoxide==null?null:c.carbon_monoxide/1000,O3:c.ozone??null},measurement_timestamp:timestamp,freshness_status:timestamp?freshness_status:"UNAVAILABLE",prediction:null,anomaly:"Unknown",anomaly_status:"Unknown",is_anomaly:false,anomaly_score:null,hotspot:false};
}
async function directTelemetry(){
 const lat=BARAMATI_STATIONS.map(x=>x.latitude).join(","),lon=BARAMATI_STATIONS.map(x=>x.longitude).join(",");
 const url=`https://air-quality-api.open-meteo.com/v1/air-quality?latitude=${lat}&longitude=${lon}&current=us_aqi,pm2_5,pm10,nitrogen_dioxide,sulphur_dioxide,carbon_monoxide,ozone&timezone=Asia/Kolkata`;
 const response=await fetch(url,{signal:AbortSignal.timeout(15000)});
 if(!response.ok)throw new Error(`Open-Meteo HTTP ${response.status}`);
 const raw=await response.json(),items=Array.isArray(raw)?raw:[raw];
 if(items.length!==BARAMATI_STATIONS.length)throw new Error("Unexpected Open-Meteo location count");
 const locations=items.map((x,i)=>mapRecord(x,BARAMATI_STATIONS[i]));
 const valid=locations.filter(x=>x.aqi!=null),avg=valid.length?Math.round(valid.reduce((a,x)=>a+x.aqi,0)/valid.length*10)/10:null;
 valid.slice().sort((a,b)=>b.aqi-a.aqi).forEach((x,i)=>{x.hotspot_rank=i+1;x.relative_to_average_percent=avg?Math.round((x.aqi-avg)/avg*1000)/10:null;x.hotspot=avg?x.aqi>=avg*1.15:false;});
 return{liveData:valid.length?{status:"success",source:"Open-Meteo Air Quality API",aqi_scale:"US AQI",location:{name:valid[0].name,latitude:valid[0].latitude,longitude:valid[0].longitude},...valid[0]}:null,mapData:{status:"success",source:"Open-Meteo Air Quality API",aqi_scale:"US AQI",average_aqi:avg,monitored_locations:locations.length,anomalies_detected:0,hotspots_detected:locations.filter(x=>x.hotspot).length,locations}};
}
export async function fetchDigitalTwinTelemetry(){
 const https=typeof window!=="undefined"&&window.location.protocol==="https:",local=/127.0.0.1|localhost/.test(API_BASE_URL);
 if(!(https&&local)){try{const [l,m]=await Promise.all([fetch(`${API_BASE_URL}/api/live`,{signal:AbortSignal.timeout(5000)}),fetch(`${API_BASE_URL}/api/map-data`,{signal:AbortSignal.timeout(5000)})]);if(l.ok&&m.ok)return{liveData:await l.json(),mapData:await m.json(),isFallback:false,error:null};}catch(e){console.warn("Backend unavailable; trying Open-Meteo",e.message);}}
 try{return{...(await directTelemetry()),isFallback:false,error:null};}
 catch(e){return{liveData:null,mapData:{status:"unavailable",source:"No live source available",aqi_scale:"US AQI",average_aqi:null,monitored_locations:BARAMATI_STATIONS.length,anomalies_detected:0,hotspots_detected:0,locations:BARAMATI_STATIONS.map(x=>({...x,aqi:null,aqi_status:"Unavailable",pollutants:{},prediction:null,anomaly:"Unknown",anomaly_status:"Unknown",is_anomaly:false,anomaly_score:null,hotspot:false}))},isFallback:true,error:e.message};}
}
export async function predictAnomaly(payload){
 const response=await fetch(`${API_BASE_URL}/api/predict`,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(payload),signal:AbortSignal.timeout(4000)});
 if(!response.ok)throw new Error("Baramati-validated anomaly model is not available yet.");
 return response.json();
}


export async function scorePilot(pollutants) {
 const response=await fetch(`${API_BASE_URL}/api/ml/pilot/score`,{
  method:"POST",
  headers:{"Content-Type":"application/json"},
  body:JSON.stringify({pollutants}),
  signal:AbortSignal.timeout(10000),
 });
 if(!response.ok){
  let detail=`Pilot API HTTP ${response.status}`;
  try{const body=await response.json();detail=body.detail||detail;}catch{/* Ignore non-JSON error responses. */}
  throw new Error(typeof detail==="string"?detail:"Pilot scoring request failed");
 }
 return response.json();
}
