import { useState, useEffect, useCallback } from 'react';
import { Navigate } from 'react-router-dom';
import { api } from './services/api';
import './ClubDashboard.css';

export default function SiteAdminPanel({ me }) {
  const [overview, setOverview] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState('');
  const [syncResult, setSyncResult] = useState(null);
  const [syncingMeta, setSyncingMeta] = useState(false);

  const [newClubName, setNewClubName] = useState('');
  const [newClubTag, setNewClubTag] = useState('');
  const [newClubDesc, setNewClubDesc] = useState('');
  const [creatingClub, setCreatingClub] = useState(false);
  const [clubSuccess, setClubSuccess] = useState('');

  const loadOverview = useCallback(async () => {
    setError('');
    try {
      const data = await api.fetchSiteAdminOverview();
      setOverview(data);
    } catch (err) {
      setError(err.message || 'Failed to load site admin data.');
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (!me?.is_admin) return;
    let active = true;
    api.fetchSiteAdminOverview()
      .then((data) => {
        if (active) setOverview(data);
      })
      .catch((err) => {
        if (active) setError(err.message || 'Failed to load site admin data.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [me?.is_admin]);

  if (me && !me.is_admin) {
    return <Navigate to="/" replace />;
  }

  const handleMockMetaSync = async () => {
    setSyncingMeta(true);
    setError('');
    setSyncResult(null);
    try {
      const res = await api.triggerMockMetaSync();
      setSyncResult(res);
    } catch (err) {
      setError(err.message || 'Error triggering metagame sync.');
    } finally {
      setSyncingMeta(false);
    }
  };

  const handleCreateClub = async (e) => {
    e.preventDefault();
    if (!newClubName.trim() || !newClubTag.trim()) return;
    setCreatingClub(true);
    setError('');
    setClubSuccess('');
    try {
      await api.createClub({
        name: newClubName.trim(),
        tag: newClubTag.trim(),
        description: newClubDesc.trim()
      });
      setClubSuccess(`Club "${newClubName.trim()}" created successfully.`);
      setNewClubName('');
      setNewClubTag('');
      setNewClubDesc('');
      await loadOverview();
    } catch (err) {
      setError(err.message || 'Failed to create club.');
    } finally {
      setCreatingClub(false);
    }
  };

  return (
    <div className="club-page-wrapper">
      <div className="glass-panel club-header-banner" style={{ marginBottom: '20px' }}>
        <div style={{ flex: 1 }}>
          <span className="club-badge-icon">🛠️</span>
          <div style={{ display: 'inline-block', verticalAlign: 'middle', marginLeft: '15px' }}>
            <h1 className="club-title">Site Administration</h1>
            <p className="club-meta">Global platform controls, metagame updates, and club management</p>
          </div>
        </div>
      </div>

      {error && <div className="club-alert club-alert-error">❌ {error}</div>}
      {clubSuccess && <div className="club-alert club-alert-success">✓ {clubSuccess}</div>}

      {loading ? (
        <div className="club-loading-container" style={{ minHeight: '220px' }}>
          <div className="spinner"></div>
          <p>Loading site administration...</p>
        </div>
      ) : overview && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
          {/* Global KPIs */}
          <div className="site-admin-kpis">
            <div className="glass-panel site-admin-kpi-card">
              <span className="kpi-label">Users</span>
              <span className="kpi-value">{overview.users_count}</span>
            </div>
            <div className="glass-panel site-admin-kpi-card">
              <span className="kpi-label">Players</span>
              <span className="kpi-value">{overview.players_count}</span>
            </div>
            <div className="glass-panel site-admin-kpi-card">
              <span className="kpi-label">Matches</span>
              <span className="kpi-value">{overview.matches_count}</span>
            </div>
            <div className="glass-panel site-admin-kpi-card">
              <span className="kpi-label">Clubs</span>
              <span className="kpi-value">{overview.clubs_count}</span>
            </div>
          </div>

          {/* Metagame Updater (Mock) */}
          <div className="glass-panel club-panel-section">
            <div className="site-admin-section-header">
              <div>
                <h2 style={{ margin: 0 }}>🌐 Metagame Updater</h2>
                <p className="small text-muted" style={{ marginTop: '6px' }}>
                  Current data: <strong>{overview.meta_brawler_stats_count}</strong> global brawler stats ·{' '}
                  <strong>{overview.meta_map_stats_count}</strong> map stats · Last sync:{' '}
                  <strong>{overview.last_meta_sync ? new Date(overview.last_meta_sync).toLocaleString() : 'Never'}</strong>
                </p>
              </div>
              <button
                type="button"
                className="btn btn-primary"
                onClick={handleMockMetaSync}
                disabled={syncingMeta}
              >
                {syncingMeta ? '⏳ Disparando...' : '🔄 Actualizar Metagame'}
              </button>
            </div>

            {syncResult && (
              <div className="club-alert club-alert-success" style={{ marginTop: '14px', marginBottom: 0 }}>
                <strong>[{syncResult.status.toUpperCase()}]</strong> {syncResult.message}{' '}
                {syncResult.actions_url && (
                  <a
                    href={syncResult.actions_url}
                    target="_blank"
                    rel="noreferrer"
                    style={{ color: '#fff', textDecoration: 'underline', marginLeft: '6px' }}
                  >
                    Ver en GitHub Actions ↗
                  </a>
                )}
              </div>
            )}
          </div>

          {/* Clubs Management */}
          <div className="club-grid-layout">
            <div className="glass-panel club-panel-section">
              <h2 style={{ marginTop: 0 }}>🛡️ Registered Clubs ({overview.clubs.length})</h2>
              {overview.clubs.length === 0 ? (
                <p className="text-muted">No clubs registered yet.</p>
              ) : (
                <div className="clubs-list">
                  {overview.clubs.map((c) => (
                    <div key={c.id} className="club-list-item">
                      <div>
                        <strong>{c.name}</strong> <span className="club-tag-badge">{c.tag}</span>
                        {c.description && <p className="small text-muted" style={{ margin: '4px 0 0' }}>{c.description}</p>}
                      </div>
                      <span className="role-tag">{c.members_count} members</span>
                    </div>
                  ))}
                </div>
              )}
            </div>

            <div className="glass-panel club-panel-section">
              <h2 style={{ marginTop: 0 }}>➕ Create New Club</h2>
              <form onSubmit={handleCreateClub} className="club-form">
                <div className="form-group">
                  <label>Club Name</label>
                  <input
                    type="text"
                    placeholder="e.g. Brawl Legends"
                    value={newClubName}
                    onChange={(e) => setNewClubName(e.target.value)}
                    required
                  />
                </div>
                <div className="form-group">
                  <label>In-Game Club Tag</label>
                  <input
                    type="text"
                    placeholder="e.g. #2GGY8V9"
                    value={newClubTag}
                    onChange={(e) => setNewClubTag(e.target.value)}
                    required
                  />
                </div>
                <div className="form-group">
                  <label>Description</label>
                  <textarea
                    placeholder="Club description..."
                    value={newClubDesc}
                    onChange={(e) => setNewClubDesc(e.target.value)}
                    rows={3}
                  />
                </div>
                <button type="submit" className="btn btn-primary" disabled={creatingClub}>
                  {creatingClub ? 'Creating...' : 'Create Club'}
                </button>
              </form>
            </div>
          </div>

          {/* Sync Logs */}
          <div className="glass-panel club-panel-section">
            <h2 style={{ marginTop: 0 }}>📜 Recent Match Sync Logs ({(overview.sync_logs || []).length})</h2>
            {!overview.sync_logs || overview.sync_logs.length === 0 ? (
              <p className="text-muted">No sync logs recorded yet.</p>
            ) : (
              <div style={{ overflowX: 'auto' }}>
                <table className="club-leaderboard-table">
                  <thead>
                    <tr>
                      <th>Player</th>
                      <th>Status</th>
                      <th>New</th>
                      <th>Overlap</th>
                      <th>Gap?</th>
                      <th>When</th>
                    </tr>
                  </thead>
                  <tbody>
                    {overview.sync_logs.map((log) => (
                      <tr key={log.id}>
                        <td>
                          <strong>{log.player_name}</strong>{' '}
                          <span className="small text-muted">{log.player_tag}</span>
                        </td>
                        <td>
                          <span style={{ color: log.status === 'ok' ? '#2ecc71' : '#ff4d4f', fontWeight: 700 }}>
                            {log.status.toUpperCase()}
                          </span>
                        </td>
                        <td>+{log.new_matches_count} / {log.api_items_count}</td>
                        <td>{log.overlap_count}</td>
                        <td>
                          {log.gap_suspected ? (
                            <span className="command-badge-warn">⚠️ GAP</span>
                          ) : (
                            <span className="small text-muted">OK</span>
                          )}
                        </td>
                        <td className="small text-muted">
                          {new Date(log.created_at).toLocaleString()}
                          {log.error_message && (
                            <div style={{ color: '#ff4d4f', marginTop: '2px' }}>{log.error_message}</div>
                          )}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
