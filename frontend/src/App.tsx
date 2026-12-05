import { Route, Routes } from "react-router-dom";
import Layout from "./components/Layout";
import { Empty } from "./components/ui";
import BenchmarkLab from "./pages/BenchmarkLab";
import { CallDetailPage, CallList } from "./pages/CallMonitor";
import CommandCenter from "./pages/CommandCenter";
import PolicyStudio from "./pages/PolicyStudio";
import { ViolationDetailPage, ViolationList } from "./pages/Violations";

export default function App() {
  return (
    <Routes>
      <Route element={<Layout />}>
        <Route index element={<CommandCenter />} />
        <Route path="calls" element={<CallList />} />
        <Route path="calls/:id" element={<CallDetailPage />} />
        <Route path="violations" element={<ViolationList />} />
        <Route path="violations/:id" element={<ViolationDetailPage />} />
        <Route path="policies" element={<PolicyStudio />} />
        <Route path="benchmarks" element={<BenchmarkLab />} />
        <Route path="*" element={<Empty title="Page not found" />} />
      </Route>
    </Routes>
  );
}
