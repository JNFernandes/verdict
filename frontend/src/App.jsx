import { useState, useEffect } from 'react'
import {
  Chart as ChartJS,
  CategoryScale, LinearScale,
  PointElement, LineElement,
  Title, Tooltip, Legend,
} from 'chart.js'
import { Line } from 'react-chartjs-2'

ChartJS.register(CategoryScale, LinearScale, PointElement, LineElement, Title, Tooltip, Legend)

const API = ''

// ── Helpers ───────────────────────────────────────────────────────────────────

function scoreColor(s) {
  if (s >= 0.9) return '#0a6e3b'
  if (s >= 0.7) return '#d97706'
  return '#9b1c1c'
}

function scoreBg(s) {
  if (s >= 0.9) return '#e6f7ee'
  if (s >= 0.7) return '#fef3c7'
  return '#fce8e8'
}

function ScoreBar({ score }) {
  return (
    <span style={{ display: 'inline-flex', alignItems: 'center', gap: 6 }}>
      <span
        style={{
          fontSize: 12, fontWeight: 500,
          color: scoreColor(score),
          minWidth: 36,
        }}>
        {score.toFixed(3)}
      </span>
      <span className="score-bar-bg">
        <span
          className="score-bar-fill"
          style={{
            width: `${score * 100}%`,
            background: scoreColor(score),
          }}
        />
      </span>
    </span>
  )
}

function Spinner() {
  return (
    <svg className="spinning" width="16" height="16" viewBox="0 0 24 24"
      fill="none" stroke="#9ca3a0" strokeWidth="2.5" strokeLinecap="round">
      <path d="M21 12a9 9 0 1 1-6.219-8.56"/>
    </svg>
  )
}

// ── Trend chart ───────────────────────────────────────────────────────────────

function TrendChart({ suiteTrend }) {
  if (!suiteTrend?.length) return (
    <div className="empty-state" style={{ height: 160 }}>No trend data yet</div>
  )

  const labels = suiteTrend.map(r =>
    r.timestamp.slice(5, 16).replace('T', ' ')
  )

  const data = {
    labels,
    datasets: [
      {
        label: 'Mean score',
        data: suiteTrend.map(r => r.score),
        borderColor: '#534AB7',
        backgroundColor: 'rgba(83,74,183,0.1)',
        tension: 0.3,
        fill: true,
        pointRadius: 4,
        pointBackgroundColor: suiteTrend.map(r =>
          r.score >= 0.9 ? '#0a6e3b' : r.score >= 0.7 ? '#d97706' : '#9b1c1c'
        ),
      },
      {
        label: 'Pass rate',
        data: suiteTrend.map(r => r.pass_rate),
        borderColor: '#1D9E75',
        backgroundColor: 'rgba(29,158,117,0.05)',
        tension: 0.3,
        fill: false,
        pointRadius: 3,
        borderDash: [4, 3],
      },
    ],
  }

  const options = {
    responsive: true,
    maintainAspectRatio: false,
    scales: {
      y: { min: 0, max: 1, ticks: { font: { size: 10 } } },
      x: { ticks: { font: { size: 10 }, maxRotation: 30 } },
    },
    plugins: {
      legend: { labels: { font: { size: 11 } } },
      title:  { display: false },
    },
  }

  return (
    <div style={{ height: 200 }}>
      <Line data={data} options={options} />
    </div>
  )
}

// ── Run detail modal ──────────────────────────────────────────────────────────

function RunDetail({ runId, onClose }) {
  const [detail, setDetail] = useState(null)

  useEffect(() => {
    fetch(`${API}/runs/${runId}`)
      .then(r => r.json())
      .then(setDetail)
      .catch(() => {})
  }, [runId])

  if (!detail) return (
    <div style={{
      position: 'fixed', inset: 0, background: 'rgba(0,0,0,0.3)',
      display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 50,
    }}>
      <div style={{ background: '#fff', borderRadius: 14, padding: 32 }}>
        <Spinner />
      </div>
    </div>
  )

  return (
    <div style={{
      position: 'fixed', inset: 0, background: 'rgba(0,0,0,0.35)',
      display: 'flex', alignItems: 'center', justifyContent: 'center', zIndex: 50,
    }} onClick={onClose}>
      <div style={{
        background: '#fff', borderRadius: 14, padding: 24, width: 640,
        maxHeight: '80vh', overflowY: 'auto', boxShadow: '0 20px 60px rgba(0,0,0,0.2)',
      }} onClick={e => e.stopPropagation()}>
        <div style={{ display: 'flex', justifyContent: 'space-between', marginBottom: 16 }}>
          <div>
            <p style={{ fontSize: 14, fontWeight: 500 }}>{detail.run_id}</p>
            <p style={{ fontSize: 12, color: '#9ca3a0', marginTop: 2 }}>
              {detail.suite} → {detail.target} · {detail.timestamp.slice(0, 16).replace('T', ' ')}
            </p>
          </div>
          <button onClick={onClose} style={{
            background: 'none', border: 'none', cursor: 'pointer',
            fontSize: 18, color: '#9ca3a0',
          }}>×</button>
        </div>

        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(3,1fr)', gap: 8, marginBottom: 16 }}>
          {[
            ['Mean score', detail.mean_score.toFixed(3)],
            ['Pass rate', `${(detail.pass_rate * 100).toFixed(0)}%`],
            ['Cases', `${detail.passed_cases}/${detail.total_cases}`],
          ].map(([l, v]) => (
            <div key={l} style={{ background: '#f7f7f5', borderRadius: 8, padding: '10px 12px' }}>
              <p style={{ fontSize: 10, color: '#9ca3a0', marginBottom: 2 }}>{l}</p>
              <p style={{ fontSize: 18, fontWeight: 500 }}>{v}</p>
            </div>
          ))}
        </div>

        <table className="data-table">
          <thead>
            <tr>
              <th>Test case</th>
              <th>Score</th>
              <th>Pass</th>
              <th>Evaluators</th>
            </tr>
          </thead>
          <tbody>
            {detail.results?.map((r, i) => (
              <tr key={i}>
                <td style={{ fontFamily: 'monospace', fontSize: 11 }}>{r.test_case_id}</td>
                <td><ScoreBar score={r.final_score} /></td>
                <td>{r.passed ? '✓' : '✗'}</td>
                <td>
                  {r.eval_scores?.map((e, j) => (
                    <span key={j} className="eval-pill">
                      {e.evaluator}: {e.score.toFixed(2)}
                    </span>
                  ))}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  )
}

// ── Main App ──────────────────────────────────────────────────────────────────

export default function App() {
  const [suites,      setSuites]      = useState([])
  const [activeSuite, setActiveSuite] = useState(null)
  const [runs,        setRuns]        = useState([])
  const [scores,      setScores]      = useState(null)
  const [regression,  setRegression]  = useState(null)
  const [stats,       setStats]       = useState(null)
  const [loading,     setLoading]     = useState(false)
  const [detailRun,   setDetailRun]   = useState(null)

  // load suites and global stats on mount
  useEffect(() => {
    fetch(`${API}/suites`).then(r => r.json()).then(d => {
      setSuites(d.suites || [])
      if (d.suites?.length) setActiveSuite(d.suites[0])
    }).catch(() => {})

    fetch(`${API}/stats`).then(r => r.json()).then(setStats).catch(() => {})
  }, [])

  // load runs and scores when suite changes
  useEffect(() => {
    if (!activeSuite) return
    setLoading(true)

    Promise.all([
      fetch(`${API}/runs?suite=${activeSuite}&limit=20`).then(r => r.json()),
      fetch(`${API}/scores/${activeSuite}`).then(r => r.json()),
      fetch(`${API}/regressions/${activeSuite}`).then(r => r.json()),
    ]).then(([runsData, scoresData, regData]) => {
      setRuns(runsData.runs || [])
      setScores(scoresData)
      setRegression(regData)
    }).catch(() => {}).finally(() => setLoading(false))
  }, [activeSuite])

  const latestRun = runs[0]

  return (
    <div style={{ display: 'flex', flexDirection: 'column', height: '100vh' }}>

      {/* Top bar */}
      <div className="topbar">
        <div style={{ display: 'flex', alignItems: 'center', gap: 10 }}>
          <div style={{
            width: 28, height: 28, borderRadius: 8,
            background: '#534AB7',
            display: 'flex', alignItems: 'center', justifyContent: 'center',
          }}>
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none"
              stroke="#fff" strokeWidth="2" strokeLinecap="round">
              <polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/>
            </svg>
          </div>
          <span style={{ fontSize: 15, fontWeight: 500, color: '#1a1a18' }}>
            Verdict
          </span>
        </div>
        <div style={{ display: 'flex', alignItems: 'center', gap: 12 }}>
          {stats && (
            <span style={{ fontSize: 11, color: '#9ca3a0' }}>
              {stats.total_runs} runs · {stats.total_cases} cases · {stats.suites} suites
            </span>
          )}
          <select
            className="suite-select"
            value={activeSuite || ''}
            onChange={e => setActiveSuite(e.target.value)}
          >
            {suites.map(s => <option key={s} value={s}>{s}</option>)}
          </select>
        </div>
      </div>

      <div className="main-layout">

        {/* Sidebar — suite list */}
        <div className="sidebar">
          <div className="sidebar-label">Suites</div>
          {suites.map(s => (
            <div
              key={s}
              className={`suite-item ${activeSuite === s ? 'active' : ''}`}
              onClick={() => setActiveSuite(s)}
            >
              {s}
            </div>
          ))}

          {suites.length === 0 && (
            <p style={{ fontSize: 11, color: '#b4b2a9', lineHeight: 1.6 }}>
              No runs yet.<br/>
              Run:<br/>
              <code style={{ fontSize: 10 }}>verdict run --suite ... --target ...</code>
            </p>
          )}
        </div>

        {/* Main content */}
        <div className="content">
          {loading && (
            <div style={{ display: 'flex', justifyContent: 'center', padding: 40 }}>
              <Spinner />
            </div>
          )}

          {!loading && activeSuite && (
            <div className="animate-fade">

              {/* Regression alert */}
              {regression?.has_regression && (
                <div className="regression-alert">
                  <span style={{ fontSize: 18 }}>⚠</span>
                  <div>
                    <strong>Regression detected</strong> — score dropped {Math.abs(regression.score_delta).toFixed(3)} vs previous run.
                    {regression.regressions?.length > 0 && (
                      <span> Affected: {regression.regressions.map(r => r.test_case_id).join(', ')}</span>
                    )}
                  </div>
                </div>
              )}

              {regression && !regression.has_regression && regression.score_delta !== undefined && (
                <div className="improvement-alert">
                  <span style={{ fontSize: 18 }}>✓</span>
                  <span>
                    No regression vs previous run
                    {regression.score_delta > 0 && ` (delta: +${regression.score_delta.toFixed(3)})`}
                    {regression.score_delta < 0 && ` (delta: ${regression.score_delta.toFixed(3)})`}
                  </span>
                </div>
              )}

              {/* Metric cards */}
              {latestRun && (
                <div className="metrics-row">
                  <div className="metric-card">
                    <div className="metric-label">Mean score</div>
                    <div className="metric-value" style={{ color: scoreColor(latestRun.mean_score) }}>
                      {latestRun.mean_score.toFixed(3)}
                    </div>
                    <div className="metric-sub" style={{ color: '#9ca3a0' }}>latest run</div>
                  </div>
                  <div className="metric-card">
                    <div className="metric-label">Pass rate</div>
                    <div className="metric-value" style={{ color: latestRun.pass_rate >= 0.8 ? '#0a6e3b' : '#9b1c1c' }}>
                      {(latestRun.pass_rate * 100).toFixed(0)}%
                    </div>
                    <div className="metric-sub" style={{ color: '#9ca3a0' }}>
                      {latestRun.passed_cases}/{latestRun.total_cases} cases
                    </div>
                  </div>
                  <div className="metric-card">
                    <div className="metric-label">Total runs</div>
                    <div className="metric-value">{runs.length}</div>
                    <div className="metric-sub" style={{ color: '#9ca3a0' }}>this suite</div>
                  </div>
                  <div className="metric-card">
                    <div className="metric-label">Tokens used</div>
                    <div className="metric-value" style={{ fontSize: 16 }}>
                      {latestRun.total_tokens.toLocaleString()}
                    </div>
                    <div className="metric-sub" style={{ color: '#9ca3a0' }}>latest run</div>
                  </div>
                </div>
              )}

              {/* Score trend chart */}
              <div className="card">
                <div className="card-header">
                  <span className="card-title">Score trend — {activeSuite}</span>
                  <span style={{ fontSize: 11, color: '#9ca3a0' }}>{runs.length} runs</span>
                </div>
                <div className="card-body">
                  <TrendChart suiteTrend={scores?.suite_trend} />
                </div>
              </div>

              {/* Test case breakdown */}
              {scores?.cases && Object.keys(scores.cases).length > 0 && (
                <div className="card">
                  <div className="card-header">
                    <span className="card-title">Test cases</span>
                    <span style={{ fontSize: 11, color: '#9ca3a0' }}>latest scores</span>
                  </div>
                  <div className="card-body" style={{ padding: 0 }}>
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th>ID</th>
                          <th>Latest score</th>
                          <th>Runs</th>
                          <th>Min</th>
                          <th>Max</th>
                        </tr>
                      </thead>
                      <tbody>
                        {Object.entries(scores.cases).map(([id, history]) => {
                          if (!history.length) return null
                          const latest  = history[0].score
                          const allScores = history.map(h => h.score)
                          const min = Math.min(...allScores)
                          const max = Math.max(...allScores)
                          return (
                            <tr key={id}>
                              <td style={{ fontFamily: 'monospace', fontSize: 11 }}>{id}</td>
                              <td><ScoreBar score={latest} /></td>
                              <td style={{ color: '#9ca3a0' }}>{history.length}</td>
                              <td style={{ color: scoreColor(min), fontSize: 11 }}>{min.toFixed(3)}</td>
                              <td style={{ color: scoreColor(max), fontSize: 11 }}>{max.toFixed(3)}</td>
                            </tr>
                          )
                        })}
                      </tbody>
                    </table>
                  </div>
                </div>
              )}

              {/* Run history */}
              <div className="card">
                <div className="card-header">
                  <span className="card-title">Run history</span>
                </div>
                <div className="card-body" style={{ padding: 0 }}>
                  {runs.length === 0 ? (
                    <div className="empty-state">No runs yet for this suite</div>
                  ) : (
                    <table className="data-table">
                      <thead>
                        <tr>
                          <th>Run ID</th>
                          <th>Target</th>
                          <th>Date</th>
                          <th>Score</th>
                          <th>Pass rate</th>
                          <th>Cases</th>
                          <th>Tokens</th>
                          <th></th>
                        </tr>
                      </thead>
                      <tbody>
                        {runs.map((r, i) => (
                          <tr key={r.run_id} style={{ cursor: 'pointer' }}
                            onClick={() => setDetailRun(r.run_id)}>
                            <td style={{ fontFamily: 'monospace', fontSize: 10, color: '#9ca3a0' }}>
                              {r.run_id.slice(-12)}
                            </td>
                            <td>
                              <span className="badge badge-target">{r.target}</span>
                            </td>
                            <td style={{ color: '#9ca3a0', fontSize: 11 }}>
                              {r.timestamp.slice(0, 16).replace('T', ' ')}
                            </td>
                            <td><ScoreBar score={r.mean_score} /></td>
                            <td>
                              <span style={{ color: r.pass_rate >= 0.8 ? '#0a6e3b' : '#9b1c1c', fontSize: 12 }}>
                                {(r.pass_rate * 100).toFixed(0)}%
                              </span>
                            </td>
                            <td style={{ color: '#9ca3a0' }}>{r.passed_cases}/{r.total_cases}</td>
                            <td style={{ color: '#9ca3a0' }}>{r.total_tokens.toLocaleString()}</td>
                            <td style={{ color: '#9ca3a0', fontSize: 11 }}>→</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  )}
                </div>
              </div>

            </div>
          )}

          {!loading && !activeSuite && (
            <div className="empty-state">
              <svg width="40" height="40" viewBox="0 0 24 24" fill="none"
                stroke="#d1d0cb" strokeWidth="1.5" strokeLinecap="round">
                <polyline points="22 12 18 12 15 21 9 3 6 12 2 12"/>
              </svg>
              <p>No runs yet. Run a test suite to see results here.</p>
              <code style={{ fontSize: 11, color: '#9ca3a0', background: '#f7f7f5', padding: '4px 8px', borderRadius: 6 }}>
                verdict run --suite test_suites/example.json --target mock
              </code>
            </div>
          )}

        </div>
      </div>

      {/* Run detail modal */}
      {detailRun && (
        <RunDetail runId={detailRun} onClose={() => setDetailRun(null)} />
      )}

    </div>
  )
}