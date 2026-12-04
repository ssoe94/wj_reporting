import { useEffect } from 'react';
import { useLocation } from 'react-router-dom';
import AssemblyRecordsPage from './Records';
import AssemblyNewPage from './New';

export default function AssemblyPage() {
  const location = useLocation();
  
  useEffect(() => {
    if (location.hash) {
      const id = location.hash.replace('#', '');
      const el = document.getElementById(id);
      if (el) {
        setTimeout(() => {
          el.scrollIntoView({ behavior: 'smooth' });
        }, 50);
      } else if (id === 'top') {
        setTimeout(() => window.scrollTo({ top: 0, behavior: 'smooth' }), 50);
      }
    }
  }, [location.hash]);

  return (
    <div className="assembly-page">
      <section id="top">
        <AssemblyRecordsPage />
      </section>

      {/* New Record Section */}
      <section id="new">
        <AssemblyNewPage />
      </section>
    </div>
  );
} 