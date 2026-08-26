import type { Metadata } from "next";
import ModelReviewWorkspace from "./workspace";

export const metadata: Metadata = {
  title: "Model review | Nunmai",
  description: "Compare retained model evidence and record a governed candidate decision.",
};

export default function ModelReviewPage() {
  return <ModelReviewWorkspace />;
}
