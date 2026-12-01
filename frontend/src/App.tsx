import React, { useState, useEffect, useLayoutEffect, useRef } from 'react';
import { Navbar } from './components/Navbar';
import { LegalNotices } from './components/LegalNotices';
import { ChatInterface } from './components/chat/ChatInterface';
import { ViewsInterface } from './components/views/ViewsInterface';
import { DiffInterface } from './components/diff/DiffInterface';
import { ComparisonProvider } from './context/ComparisonProvider';
import { useComparison } from './context/comparisonContext';
import { checkBackendHealth, HealthStatus } from './services/api';
import type { AppView } from './types/comparison';

const AppShell: React.FC = () => {
  const { activeView, comparison } = useComparison();
  const [showLegalNotices, setShowLegalNotices] = useState(false);
  const [health, setHealth] = useState<HealthStatus>({
    backendAvailable: false,
    model: 'none',
    message: 'Checking connection...'
  });

  const scrollPositionsRef = useRef<Partial<Record<AppView, number>>>({});
  const previousViewRef = useRef<AppView | null>(null);
  const isRestoringScrollRef = useRef(false);

  const refreshHealth = async () => {
    const status = await checkBackendHealth();
    setHealth(status);
  };

  useEffect(() => {
    let isMounted = true;
    checkBackendHealth().then((status) => {
      if (isMounted) {
        setHealth(status);
      }
    });

    const interval = setInterval(() => {
      checkBackendHealth().then((status) => {
        if (isMounted) {
          setHealth(status);
        }
      });
    }, 15000);

    return () => {
      isMounted = false;
      clearInterval(interval);
    };
  }, []);

  useLayoutEffect(() => {
    const previousView = previousViewRef.current;
    previousViewRef.current = activeView;

    if (previousView !== null && previousView !== activeView) {
      const targetY = scrollPositionsRef.current[activeView] ?? 0;
      isRestoringScrollRef.current = true;
      window.scrollTo(0, targetY);
      isRestoringScrollRef.current = false;
    }

    const handleWindowScroll = () => {
      if (isRestoringScrollRef.current) {
        return;
      }
      scrollPositionsRef.current[activeView] = window.scrollY;
    };

    window.addEventListener('scroll', handleWindowScroll, { passive: true });
    return () => {
      window.removeEventListener('scroll', handleWindowScroll);
    };
  }, [activeView]);

  return (
    <div className="min-h-screen bg-[#fafafa] text-[#171717] flex flex-col font-sans">
      <Navbar health={health} onRefreshHealth={refreshHealth} />

      <main className="flex-1 px-4 sm:px-6 py-5 flex flex-col justify-center">
        <div className={activeView === 'chat' ? 'flex flex-col flex-1' : 'hidden'}>
          <ChatInterface selectedStep={comparison.target.stepId} />
        </div>
        <div className={activeView === 'diff' ? 'flex flex-col flex-1' : 'hidden'}>
          <DiffInterface />
        </div>
        <div className={activeView === 'arc42' ? 'flex flex-col flex-1' : 'hidden'}>
          <ViewsInterface />
        </div>
      </main>

      {/* Vercel minimalist footer */}
      <footer className="py-1.5 px-6 border-t border-[#ebebeb] bg-[#ffffff] text-[11px] font-mono text-[#8f8f8f] flex flex-wrap items-center justify-between gap-2 max-w-7xl mx-auto w-full">
        <span>AMOS Winter Semester 2026/27 · Project 1 (iteratec) · SunsetTracker</span>
        <span>Deterministic Code Ingestion · AST Traceability · Neo4j & PostgreSQL 17</span>
        <button type="button" onClick={() => setShowLegalNotices(true)} className="underline hover:text-[#171717]">Legal Notices</button>
      </footer>
      {showLegalNotices && <LegalNotices onClose={() => setShowLegalNotices(false)} />}
    </div>
  );
};

export const App: React.FC = () => {
  return (
    <ComparisonProvider>
      <AppShell />
    </ComparisonProvider>
  );
};

export default App;
