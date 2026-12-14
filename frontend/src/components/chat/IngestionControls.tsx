import React, { useEffect, useState } from 'react';
import { RefreshCw } from 'lucide-react';
import {
  getIngestionStages,
  getIngestionStatus,
  startIngestion,
  type IngestionStatus,
} from '../../services/ingestionApi';

interface IngestionControlsProps {
  initialStepId: string;
}

export const IngestionControls: React.FC<IngestionControlsProps> = ({ initialStepId }) => {
  const [stages, setStages] = useState<string[]>([]);
  const [selectedStep, setSelectedStep] = useState(initialStepId);
  const [job, setJob] = useState<IngestionStatus | null>(null);
  const [loadingStages, setLoadingStages] = useState(true);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pollError, setPollError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    getIngestionStages()
      .then((availableStages) => {
        if (!active) return;
        setStages(availableStages);
        setSelectedStep((current) =>
          availableStages.includes(initialStepId)
            ? initialStepId
            : availableStages.includes(current)
              ? current
              : availableStages[0] ?? '',
        );
      })
      .catch((cause: unknown) => {
        if (active) setError(cause instanceof Error ? cause.message : 'Could not load ingestion stages.');
      })
      .finally(() => {
        if (active) setLoadingStages(false);
      });

    getIngestionStatus()
      .then((status) => {
        if (active) setJob(status);
      })
      .catch((cause: unknown) => {
        if (active) setError(cause instanceof Error ? cause.message : 'Could not load ingestion status.');
      });

    return () => {
      active = false;
    };
  }, [initialStepId]);

  useEffect(() => {
    if (job?.status !== 'running') return;

    let active = true;
    let polling = false;
    const intervalId = window.setInterval(() => {
      if (polling) return;
      polling = true;
      getIngestionStatus()
        .then((status) => {
          if (active) {
            setJob(status);
            setPollError(null);
          }
        })
        .catch((cause: unknown) => {
          if (active) setPollError(cause instanceof Error ? cause.message : 'Could not refresh ingestion status.');
        })
        .finally(() => {
          polling = false;
        });
    }, 1500);

    return () => {
      active = false;
      window.clearInterval(intervalId);
    };
  }, [job?.status]);

  const handleStart = async () => {
    setStarting(true);
    setError(null);
    setPollError(null);
    try {
      setJob(await startIngestion(selectedStep));
    } catch (cause: unknown) {
      setError(cause instanceof Error ? cause.message : 'Could not start ingestion.');
    } finally {
      setStarting(false);
    }
  };

  const statusMessage = () => {
    if (job?.status === 'running') return `Ingestion running for ${job.stepId}.`;
    if (job?.status === 'success') {
      return `Ingestion complete for ${job.stepId}: ${job.entityCount ?? 0} entities and ${job.relationshipCount ?? 0} relationships persisted.`;
    }
    if (job?.status === 'failed') return `Ingestion failed for ${job.stepId}: ${job.error ?? 'Unknown error.'}`;
    return '';
  };

  const status = statusMessage();
  const hasError = error || pollError || job?.status === 'failed';

  return (
    <section
      aria-label="Stage ingestion"
      className="flex flex-wrap items-center gap-2 border-t border-[#ebebeb] px-5 py-2 bg-[#ffffff]"
    >
      <label htmlFor="ingestion-stage" className="text-xs font-mono text-[#525252]">
        Analyze stage:
      </label>
      <select
        id="ingestion-stage"
        aria-label="Ingestion stage"
        value={selectedStep}
        onChange={(event) => {
          setSelectedStep(event.target.value);
          setError(null);
        }}
        disabled={loadingStages || stages.length === 0 || job?.status === 'running' || starting}
        className="bg-[#ffffff] text-[#171717] border border-[#ebebeb] rounded-[5px] px-2 py-1 text-xs font-mono disabled:opacity-60"
      >
        {stages.map((stage) => <option key={stage} value={stage}>{stage}</option>)}
      </select>
      <button
        type="button"
        onClick={handleStart}
        disabled={!selectedStep || loadingStages || starting || job?.status === 'running'}
        className="flex items-center gap-1.5 rounded-[5px] bg-[#171717] px-2.5 py-1 text-xs font-mono text-white hover:bg-[#333333] disabled:cursor-not-allowed disabled:opacity-40"
      >
        <RefreshCw className={`h-3 w-3 ${starting || job?.status === 'running' ? 'animate-spin' : ''}`} />
        {job?.status === 'running' ? 'Ingestion running' : starting ? 'Starting…' : 'Start ingestion'}
      </button>
      {status && (
        <p role={hasError ? 'alert' : 'status'} aria-live="polite" className={`m-0 text-xs ${hasError ? 'text-[#991b1b]' : 'text-[#525252]'}`}>
          {status}
        </p>
      )}
      {!status && error && <p role="alert" className="m-0 text-xs text-[#991b1b]">{error}</p>}
      {!status && !error && pollError && <p role="alert" className="m-0 text-xs text-[#991b1b]">{pollError}</p>}
      {status && (error || pollError) && (
        <p role="alert" className="m-0 text-xs text-[#991b1b]">{error ?? pollError}</p>
      )}
      {!loadingStages && stages.length === 0 && !error && (
        <p role="status" className="m-0 text-xs text-[#525252]">No ingestion stages are available.</p>
      )}
    </section>
  );
};
