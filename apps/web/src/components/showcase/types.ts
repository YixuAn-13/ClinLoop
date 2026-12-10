export interface EvalMethodRow {
  key: string;
  label: string;
  description: string;
  provider_kind: string;
  gap_recall: number;
  gap_precision: number;
  gap_f1: number;
  false_alarm_rate: number;
  evidence_coverage: number;
  handoff_omission_rate: number;
  true_positives: number;
  gaps: number;
  false_alarms: number;
  normal_opportunities: number;
  tool_calls: number;
  avg_tool_calls_per_case: number;
  waiting_runs: number;
  resumed_waits: number;
  model_calls: number;
  failed_jobs: number;
}

export interface DynamicPathStep {
  step: number;
  kind: string;
  tool: string;
  reason: string;
  result: string;
}

export interface DynamicPathShowcase {
  id: string;
  title: string;
  trigger: string;
  outcome: string;
  steps: DynamicPathStep[];
}

export interface BoundaryCase {
  id: string;
  title: string;
  category: string;
  summary: string;
  mitigation: string;
}

export interface EvalSummary {
  schema_version: string;
  synthetic_only: boolean;
  disclaimer: string;
  dataset: {
    seed: number;
    case_count: number;
    dataset_sha256: string;
    distribution: Record<string, number>;
  };
  layer1_full_corpus: {
    status: string;
    case_count: number;
    groups: EvalMethodRow[];
  };
  layer2_real_llm_16: {
    status: string;
    case_count: number;
    options_per_case: number;
    distractors_per_case: number;
    model_name: string | null;
    note: string;
    planned_groups: string[];
    groups: EvalMethodRow[];
  };
  dynamic_paths_showcase: DynamicPathShowcase[];
  failure_and_boundary_cases: BoundaryCase[];
}
