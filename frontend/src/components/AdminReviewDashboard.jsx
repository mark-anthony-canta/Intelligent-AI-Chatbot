import { useEffect, useMemo, useState } from "react";
import {
  AlertTriangle,
  CheckCircle2,
  Clock3,
  FileText,
  LogOut,
  RefreshCw,
  ShieldCheck,
  ThumbsUp,
  XCircle,
} from "lucide-react";
import ReactMarkdown from "react-markdown";
import "./AdminReviewDashboard.css";

const API_URL = import.meta.env.VITE_API_URL || "http://localhost:8000";
const TOKEN_STORAGE_KEY = "mark-ai-review-token";

const FILTERS = [
  { key: "all", label: "All" },
  { key: "helpful", label: "Helpful" },
  { key: "pending", label: "Pending" },
  { key: "incorrect", label: "Incorrect" },
  { key: "resolved", label: "Resolved" },
  { key: "dismissed", label: "Dismissed" },
];

const STATUS_DETAILS = {
  helpful: { label: "Helpful", icon: ThumbsUp },
  pending: { label: "Pending", icon: Clock3 },
  incorrect: { label: "Incorrect", icon: AlertTriangle },
  resolved: { label: "Resolved", icon: CheckCircle2 },
  dismissed: { label: "Dismissed", icon: XCircle },
};

function formatDate(value) {
  if (!value) return "Not available";
  return new Intl.DateTimeFormat(undefined, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(new Date(value));
}

export default function AdminReviewDashboard() {
  const [token, setToken] = useState(
    () => sessionStorage.getItem(TOKEN_STORAGE_KEY) || "",
  );
  const [tokenInput, setTokenInput] = useState(token);
  const [items, setItems] = useState([]);
  const [filter, setFilter] = useState("all");
  const [notes, setNotes] = useState({});
  const [loading, setLoading] = useState(false);
  const [savingId, setSavingId] = useState(null);
  const [error, setError] = useState("");

  const counts = useMemo(() => {
    const result = { all: items.length };
    for (const item of items) {
      result[item.admin_status] = (result[item.admin_status] || 0) + 1;
    }
    return result;
  }, [items]);

  const visibleItems = useMemo(
    () =>
      filter === "all"
        ? items
        : items.filter((item) => item.admin_status === filter),
    [filter, items],
  );

  async function loadFeedback(activeToken = token) {
    if (!activeToken) return;
    setLoading(true);
    setError("");
    try {
      const response = await fetch(`${API_URL}/api/admin/feedback?limit=500`, {
        headers: { "X-Admin-Token": activeToken },
      });
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Unable to load feedback.");
      setItems(data.items || []);
      setNotes(
        Object.fromEntries(
          (data.items || []).map((item) => [
            item.feedback_id,
            item.reviewer_note || "",
          ]),
        ),
      );
    } catch (requestError) {
      setError(requestError.message);
      if (requestError.message === "Invalid admin token.") {
        sessionStorage.removeItem(TOKEN_STORAGE_KEY);
        setToken("");
      }
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    if (token) loadFeedback(token);
  }, [token]);

  function signIn(event) {
    event.preventDefault();
    const cleanToken = tokenInput.trim();
    if (!cleanToken) return;
    sessionStorage.setItem(TOKEN_STORAGE_KEY, cleanToken);
    setToken(cleanToken);
  }

  function signOut() {
    sessionStorage.removeItem(TOKEN_STORAGE_KEY);
    setToken("");
    setTokenInput("");
    setItems([]);
    setError("");
  }

  async function setStatus(feedbackId, status) {
    setSavingId(feedbackId);
    setError("");
    try {
      const response = await fetch(
        `${API_URL}/api/admin/feedback/${feedbackId}/status`,
        {
          method: "POST",
          headers: {
            "Content-Type": "application/json",
            "X-Admin-Token": token,
          },
          body: JSON.stringify({
            status,
            note: notes[feedbackId]?.trim() || null,
          }),
        },
      );
      const data = await response.json();
      if (!response.ok) throw new Error(data.detail || "Unable to update feedback.");
      await loadFeedback(token);
    } catch (requestError) {
      setError(requestError.message);
    } finally {
      setSavingId(null);
    }
  }

  if (!token) {
    return (
      <main className="review-login-page">
        <section className="review-login-card">
          <div className="review-brand-icon"><ShieldCheck size={28} /></div>
          <p className="review-eyebrow">Creator access</p>
          <h1>Feedback review</h1>
          <p>Enter the private admin token configured in your backend.</p>
          <form onSubmit={signIn}>
            <label htmlFor="admin-token">Admin token</label>
            <input
              id="admin-token"
              type="password"
              value={tokenInput}
              onChange={(event) => setTokenInput(event.target.value)}
              autoComplete="current-password"
              placeholder="Enter your private token"
            />
            <button type="submit">Open dashboard</button>
          </form>
          {error && <p className="review-login-error">{error}</p>}
        </section>
      </main>
    );
  }

  return (
    <main className="review-dashboard">
      <header className="review-dashboard-header">
        <div>
          <p className="review-eyebrow">Mark AI Assistant</p>
          <h1>Answer feedback</h1>
          <p>Review customer ratings and decide which answers need correction.</p>
        </div>
        <div className="review-header-actions">
          <button type="button" onClick={() => loadFeedback()} disabled={loading}>
            <RefreshCw size={16} className={loading ? "review-spin" : ""} />
            Refresh
          </button>
          <button type="button" className="review-signout" onClick={signOut}>
            <LogOut size={16} /> Sign out
          </button>
        </div>
      </header>

      <section className="review-summary" aria-label="Feedback totals">
        {FILTERS.slice(1).map(({ key, label }) => {
          const Icon = STATUS_DETAILS[key].icon;
          return (
            <button key={key} type="button" onClick={() => setFilter(key)}>
              <Icon size={18} /><span>{label}</span><strong>{counts[key] || 0}</strong>
            </button>
          );
        })}
      </section>

      <nav className="review-filters" aria-label="Filter answers">
        {FILTERS.map(({ key, label }) => (
          <button
            key={key}
            type="button"
            className={filter === key ? "active" : ""}
            onClick={() => setFilter(key)}
          >
            {label} <span>{key === "all" ? items.length : counts[key] || 0}</span>
          </button>
        ))}
      </nav>

      {error && <div className="review-alert" role="alert">{error}</div>}

      <section className="review-list">
        {loading && !items.length ? (
          <div className="review-empty">Loading feedback…</div>
        ) : !visibleItems.length ? (
          <div className="review-empty">
            <FileText size={28} />
            <strong>No {filter === "all" ? "feedback" : filter} answers</strong>
            <span>New customer ratings will appear here.</span>
          </div>
        ) : (
          visibleItems.map((item) => {
            const details = STATUS_DETAILS[item.admin_status];
            const StatusIcon = details.icon;
            return (
              <article className="review-card" key={item.feedback_id}>
                <div className="review-card-topline">
                  <span className={`review-status ${item.admin_status}`}>
                    <StatusIcon size={14} /> {details.label}
                  </span>
                  <span>Feedback #{item.feedback_id} · {formatDate(item.feedback_created_at)}</span>
                </div>
                <div className="review-content-block">
                  <span className="review-content-label">Customer question</span>
                  <p>{item.question}</p>
                </div>
                <div className="review-content-block answer">
                  <span className="review-content-label">Assistant answer</span>
                  <ReactMarkdown>{item.answer}</ReactMarkdown>
                </div>
                {!!item.source_paths?.length && (
                  <div className="review-sources">
                    {item.source_paths.map((source) => <code key={source}>{source}</code>)}
                  </div>
                )}
                <label className="review-note">
                  <span>Private reviewer note</span>
                  <textarea
                    value={notes[item.feedback_id] || ""}
                    onChange={(event) => setNotes((current) => ({
                      ...current,
                      [item.feedback_id]: event.target.value,
                    }))}
                    placeholder="Why is this incorrect, resolved, or dismissed?"
                    rows={2}
                  />
                </label>
                <div className="review-card-actions">
                  <button type="button" className="mark-incorrect" onClick={() => setStatus(item.feedback_id, "incorrect")} disabled={savingId === item.feedback_id}>
                    <AlertTriangle size={15} /> Mark incorrect
                  </button>
                  <button type="button" onClick={() => setStatus(item.feedback_id, "resolved")} disabled={savingId === item.feedback_id}>
                    <CheckCircle2 size={15} /> Resolve
                  </button>
                  <button type="button" onClick={() => setStatus(item.feedback_id, "dismissed")} disabled={savingId === item.feedback_id}>
                    <XCircle size={15} /> Dismiss
                  </button>
                  {item.admin_status !== "helpful" && (
                    <button type="button" onClick={() => setStatus(item.feedback_id, "pending")} disabled={savingId === item.feedback_id}>
                      <Clock3 size={15} /> Reset pending
                    </button>
                  )}
                </div>
              </article>
            );
          })
        )}
      </section>
    </main>
  );
}
