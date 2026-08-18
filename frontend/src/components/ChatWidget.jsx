import ReactMarkdown from "react-markdown";
import { useEffect, useRef, useState } from "react";
import {
  Bot,
  MessageCircle,
  Send,
  ThumbsDown,
  ThumbsUp,
  X,
} from "lucide-react";
import "./ChatWidget.css";

const API_URL = import.meta.env.VITE_API_URL || "http://localhost:8000";
const CONTACT_URL = import.meta.env.VITE_CONTACT_URL || "";

function createSessionId() {
  if (globalThis.crypto?.randomUUID) {
    return globalThis.crypto.randomUUID();
  }

  return `session-${Date.now()}-${Math.random().toString(36).slice(2)}`;
}

const INITIAL_MESSAGES = [
  {
    role: "assistant",
    content: "Hi! I am Mark Anthony AI Assistant, how can I help you?",
  },
];

export default function ChatWidget() {
  const [open, setOpen] = useState(false);
  const [messages, setMessages] = useState(INITIAL_MESSAGES);
  const [input, setInput] = useState("");
  const [loading, setLoading] = useState(false);
  const [serverOnline, setServerOnline] = useState(null);
  const bottomRef = useRef(null);
  const sessionIdRef = useRef(createSessionId());

  useEffect(() => {
    if (!open) return;

    fetch(`${API_URL}/api/health`)
      .then(async (response) => {
        if (!response.ok) {
          setServerOnline(false);
          return;
        }
        const data = await response.json();
        setServerOnline(data.status === "warming" ? "warming" : true);
      })
      .catch(() => setServerOnline(false));
  }, [open]);

  useEffect(() => {
    bottomRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [messages, loading]);

  async function sendMessage(event) {
    event.preventDefault();

    const text = input.trim();
    if (!text || loading) return;

    const previousMessages = [...messages];
    const userMessage = { role: "user", content: text };

    setMessages((current) => [...current, userMessage]);
    setInput("");
    setLoading(true);

    try {
      const response = await fetch(`${API_URL}/api/chat`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          message: text,
          history: previousMessages,
          session_id: sessionIdRef.current,
        }),
      });

      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.detail || "Unable to contact the AI server.");
      }

      setMessages((current) => [
        ...current,
        {
          role: "assistant",
          content: data.answer,
          conversationId: data.conversation_id,
          responseStatus: data.response_status,
          feedback: null,
          feedbackLoading: false,
          feedbackError: null,
        },
      ]);
    } catch (error) {
      setMessages((current) => [
        ...current,
        {
          role: "assistant",
          content: `I could not reach the AI service. ${error.message}`,
        },
      ]);
    } finally {
      setLoading(false);
    }
  }

  async function submitFeedback(message, rating) {
    if (!message.conversationId || message.feedbackLoading) return;

    const updateFeedbackState = (changes) => {
      setMessages((current) =>
        current.map((item) =>
          item.conversationId === message.conversationId
            ? { ...item, ...changes }
            : item,
        ),
      );
    };

    updateFeedbackState({ feedbackLoading: true, feedbackError: null });

    try {
      const response = await fetch(`${API_URL}/api/feedback`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          conversation_id: message.conversationId,
          session_id: sessionIdRef.current,
          rating,
        }),
      });
      const data = await response.json();

      if (!response.ok) {
        throw new Error(data.detail || "Unable to save feedback.");
      }

      updateFeedbackState({
        feedback: data.rating,
        feedbackLoading: false,
        feedbackError: null,
      });
    } catch (error) {
      updateFeedbackState({
        feedbackLoading: false,
        feedbackError: error.message,
      });
    }
  }

  function clearChat() {
    setMessages(INITIAL_MESSAGES);
    setInput("");
    sessionIdRef.current = createSessionId();
  }

  return (
    <div className="ai-widget-shell">
      {open && (
        <section className="ai-chat-window" aria-label="AI assistant chat">
          <header className="ai-chat-header">
            <div className="ai-header-identity">
              <div className="ai-avatar">
                <Bot size={20} />
              </div>
              <div>
                <strong>Mark AI Assistant</strong>
                <span className="ai-status-line">
                  <span
                    className={`ai-status-dot ${
                      serverOnline === false ? "offline" : ""
                    }`}
                  />
                  {serverOnline === false
                    ? "Backend offline"
                    : serverOnline === "warming"
                      ? "Knowledge base warming up"
                      : "Server Online"}
                </span>
              </div>
            </div>

            <button
              type="button"
              className="ai-icon-button"
              onClick={() => setOpen(false)}
              aria-label="Close chat"
            >
              <X size={20} />
            </button>
          </header>

          <div className="ai-chat-toolbar">
            <span>Chats may be logged to improve approved answers.</span>
            <button type="button" onClick={clearChat}>
              Clear
            </button>
          </div>

          <div className="ai-chat-messages">
            {messages.map((message, index) => (
              <div
                key={`${message.role}-${index}`}
                className={
                  message.role === "user"
                    ? "ai-message ai-user-message"
                    : "ai-message ai-bot-message"
                }
              >
                {message.role === "assistant" ? (
                  <>
                    <ReactMarkdown>{message.content}</ReactMarkdown>

                    {message.conversationId &&
                      ["answered", "not_found"].includes(
                        message.responseStatus,
                      ) && (
                        <div className="ai-message-feedback">
                          <span className="ai-feedback-label">
                            Was this helpful?
                          </span>
                          <div className="ai-feedback-actions">
                            <button
                              type="button"
                              className={`ai-feedback-button helpful ${
                                message.feedback === "helpful" ? "active" : ""
                              }`}
                              onClick={() =>
                                submitFeedback(message, "helpful")
                              }
                              disabled={message.feedbackLoading}
                              aria-pressed={message.feedback === "helpful"}
                            >
                              <ThumbsUp size={13} />
                              Helpful
                            </button>
                            <button
                              type="button"
                              className={`ai-feedback-button not-helpful ${
                                message.feedback === "not_helpful"
                                  ? "active"
                                  : ""
                              }`}
                              onClick={() =>
                                submitFeedback(message, "not_helpful")
                              }
                              disabled={message.feedbackLoading}
                              aria-pressed={message.feedback === "not_helpful"}
                            >
                              <ThumbsDown size={13} />
                              Not helpful
                            </button>
                          </div>

                          {message.feedback && (
                            <span className="ai-feedback-thanks">
                              Thanks for your feedback.
                            </span>
                          )}

                          {message.feedback === "not_helpful" &&
                            CONTACT_URL && (
                              <a className="ai-contact-link" href={CONTACT_URL}>
                                Contact Mark for help
                              </a>
                            )}

                          {message.feedbackError && (
                            <span className="ai-feedback-error" role="alert">
                              {message.feedbackError}
                            </span>
                          )}
                        </div>
                      )}
                  </>
                ) : (
                  message.content
                )}
              </div>
            ))}

            {loading && (
              <div className="ai-message ai-bot-message ai-thinking">
                <span />
                <span />
                <span />
              </div>
            )}

            <div ref={bottomRef} />
          </div>

          <form className="ai-chat-form" onSubmit={sendMessage}>
            <input
              type="text"
              value={input}
              placeholder="Ask about your files..."
              onChange={(event) => setInput(event.target.value)}
              disabled={loading}
              aria-label="Chat message"
            />

            <button
              type="submit"
              className="ai-send-button"
              disabled={loading || !input.trim()}
              aria-label="Send message"
            >
              <Send size={18} />
            </button>
          </form>
        </section>
      )}

      <button
        type="button"
        className={`ai-chat-head ${open ? "open" : ""}`}
        onClick={() => setOpen((current) => !current)}
        aria-label={open ? "Close AI chat" : "Open AI chat"}
      >
        {open ? <X size={26} /> : <MessageCircle size={27} />}
      </button>
    </div>
  );
}
