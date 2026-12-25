import { useState, useEffect } from 'react';
import { LineChart, Line, XAxis, YAxis, CartesianGrid, Tooltip, Legend, ReferenceLine, ResponsiveContainer } from 'recharts';
import { Activity, Server, Clock, Lock } from 'lucide-react';

const API = 'http://localhost:5000';
const RANGES = { '1 hour': 1, '24 hours': 24, '7 days': 168, '30 days': 720 };
const BLUE = '#257de0';
const ORANGE = '#f47230';
const panel = { backgroundColor: 'white', padding: '20px', borderRadius: '8px', boxShadow: '0 2px 4px rgba(0,0,0,0.1)' };

const getJson = async (path) => {
  const res = await fetch(API + path);
  const body = await res.json();
  if (!res.ok) throw new Error(body.error);
  return body;
};

const format = (value) => (value == null ? '–' : value.toLocaleString(undefined, { maximumFractionDigits: 1 }));

export default function App() {
  const [hours, setHours] = useState(1);
  const [current, setCurrent] = useState(null);
  const [history, setHistory] = useState([]);
  const [error, setError] = useState(null);

  useEffect(() => {
    let stopped = false;
    const load = async () => {
      try {
        const [now, past] = await Promise.all([
          getJson('/metrics/current'),
          getJson(`/metrics/history?hours=${hours}`),
        ]);
        if (stopped) return;
        setCurrent(now);
        setHistory(past);
        setError(null);
      } catch (err) {
        if (!stopped) setError(err.message);
      }
    };
    load();
    const interval = setInterval(load, 10000); // The collector writes one sample every 10s
    return () => {
      stopped = true;
      clearInterval(interval);
    };
  }, [hours]);

  const metrics = current?.metrics ?? {};
  const alerts = current?.alerts ?? [];
  const status = error ? 'API error' : !current ? 'Loading' : alerts.length ? 'Alert' : 'Online';
  const chart = { data: history, hours };

  return (
    <div style={{ padding: '20px', fontFamily: 'sans-serif', backgroundColor: '#f5f5f5', minHeight: '100vh' }}>
      <h1 style={{ color: '#333' }}>🚀 CloudMetrics Dashboard</h1>

      {error && <Banner>Cannot load metrics: {error}</Banner>}
      {alerts.map((alert) => <Banner key={alert}>Alert: {alert}</Banner>)}

      {/* Top Cards */}
      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(200px, 1fr))', gap: '20px', marginBottom: '20px' }}>
        <Card title="Queries per second" value={format(metrics.throughput_qps)} icon={<Activity />} color={BLUE} />
        <Card title="Avg latency (ms)" value={format(metrics.avg_latency_ms)} icon={<Clock />} color={BLUE} />
        <Card title="Sessions waiting on locks" value={format(metrics.lock_waiting_sessions)} icon={<Lock />} color={BLUE} />
        <Card title="Status" value={status} icon={<Server />} color={{ Online: '#16a34a', Loading: '#666' }[status] ?? '#dc2626'} />
      </div>

      <div role="group" aria-label="Time range" style={{ marginBottom: '20px', display: 'flex', gap: '8px' }}>
        {Object.entries(RANGES).map(([label, value]) => (
          <button key={label} aria-pressed={hours === value} onClick={() => setHours(value)}
            style={{ padding: '6px 14px', borderRadius: '6px', border: '1px solid #ccc', cursor: 'pointer',
              backgroundColor: hours === value ? '#333' : 'white', color: hours === value ? 'white' : '#333' }}>
            {label}
          </button>
        ))}
      </div>

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(min(420px, 100%), 1fr))', gap: '20px', marginBottom: '20px' }}>
        <Chart {...chart} title="Throughput (queries per second)" lines={{ throughput_qps: ['Throughput', BLUE] }} />
        <Chart {...chart} title="Query latency (ms)" limit={1000}
          lines={{ avg_latency_ms: ['Average', BLUE], slowest_statement_ms: ['Slowest statement', ORANGE] }} />
        <Chart {...chart} title="Sessions waiting on locks (peak)" lines={{ lock_waiting_sessions: ['Waiting sessions', BLUE] }} />
        <Chart {...chart} title="Longest lock wait (ms, peak)" lines={{ longest_lock_wait_ms: ['Longest wait', BLUE] }} />
      </div>

      <div style={panel}>
        <h3 style={{ marginTop: 0 }}>All metrics, latest sample</h3>
        <table style={{ borderSpacing: '0 4px' }}>
          <tbody>
            {Object.entries(metrics).map(([name, value]) => (
              <tr key={name}>
                <th scope="row" style={{ textAlign: 'left', fontWeight: 'normal', color: '#666', paddingRight: '40px' }}>{name}</th>
                <td style={{ textAlign: 'right', fontVariantNumeric: 'tabular-nums' }}>{format(value)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}

function Chart({ title, data, hours, lines, limit }) {
  const now = Date.now() / 1000;
  const time = (ts, options) => new Date(ts * 1000).toLocaleString(undefined, options);
  const tick = hours <= 24 ? { hour: '2-digit', minute: '2-digit' } : { month: 'short', day: 'numeric' };
  return (
    <div style={{ ...panel, minWidth: 0 }}>
      <h3 style={{ marginTop: 0 }}>{title}</h3>
      <div style={{ height: '240px', width: '100%' }}>
        <ResponsiveContainer>
          <LineChart data={data} margin={{ right: 40 }}>
            <CartesianGrid stroke="#eee" vertical={false} />
            <XAxis dataKey="ts" type="number" domain={[now - hours * 3600, now]} allowDataOverflow
              tickFormatter={(ts) => time(ts, tick)} stroke="#666" />
            <YAxis stroke="#666" allowDecimals={false} />
            <Tooltip labelFormatter={(ts) => time(ts)} formatter={format} />
            {Object.keys(lines).length > 1 && <Legend />}
            {limit && <ReferenceLine y={limit} ifOverflow="extendDomain" stroke="#dc2626" strokeDasharray="6 4"
              label={{ value: '1 second limit', position: 'insideBottomLeft', fill: '#666', fontSize: 12 }} />}
            {Object.entries(lines).map(([key, [name, color]]) => (
              <Line key={key} dataKey={key} name={name} stroke={color} strokeWidth={2} dot={false} isAnimationActive={false} />
            ))}
          </LineChart>
        </ResponsiveContainer>
      </div>
    </div>
  );
}

function Banner({ children }) {
  return (
    <div role="alert" style={{ backgroundColor: '#fef2f2', border: '1px solid #dc2626', color: '#991b1b', borderRadius: '8px', padding: '12px 16px', marginBottom: '20px' }}>
      ⚠️ {children}
    </div>
  );
}

// Simple Sub-component for cards
function Card({ title, value, icon, color }) {
  return (
    <div style={{ ...panel, display: 'flex', alignItems: 'center', gap: '15px' }}>
      <div style={{ color: color }}>{icon}</div>
      <div>
        <p style={{ margin: 0, color: '#666', fontSize: '0.9rem' }}>{title}</p>
        <h2 style={{ margin: 0, fontSize: '1.5rem' }}>{value}</h2>
      </div>
    </div>
  );
}
