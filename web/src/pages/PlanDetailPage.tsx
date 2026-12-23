import { useParams } from "react-router-dom";
import { PlanDetailView } from "../components/PlanDetailView";

export function PlanDetailPage() {
  const { id = "" } = useParams();
  return <PlanDetailView planId={id} />;
}
