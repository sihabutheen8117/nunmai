import type { Metadata } from "next";
import RetrainingReviewWorkspace from "./workspace";

export const metadata: Metadata = {
  title: "Retraining proposal review | Nunmai",
  description: "Review monitoring alerts and request a governed candidate comparison.",
};

export default function RetrainingReviewPage() {
  return <RetrainingReviewWorkspace />;
}
