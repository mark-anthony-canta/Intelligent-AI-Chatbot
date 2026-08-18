import ChatWidget from "./components/ChatWidget";
import AdminReviewDashboard from "./components/AdminReviewDashboard";

export default function App() {
  if (window.location.pathname.startsWith("/admin/reviews")) {
    return <AdminReviewDashboard />;
  }

  return <ChatWidget />;
}
