import { previewMonitoringWorkspace } from "../../lib/monitoring";
import MonitoringWorkspace from "./workspace";

export default function MonitoringPage() {
  return <MonitoringWorkspace initialWorkspace={previewMonitoringWorkspace} />;
}
