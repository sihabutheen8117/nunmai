import { previewBatchWorkspace } from "../../lib/batch-scoring";
import BatchScoringWorkspace from "./workspace";

export default function BatchScoringPage() {
  return <BatchScoringWorkspace initialWorkspace={previewBatchWorkspace} />;
}
