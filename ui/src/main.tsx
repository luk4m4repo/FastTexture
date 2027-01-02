import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import ShareReport from './pages/ShareReport';
import Toasts from './components/Toasts';
import { isShareMode } from './api';
import './styles.css';
import './glass.css';

const container = document.getElementById('root');
if (!container) throw new Error('#root container missing');

if (isShareMode()) {
  // Static share bundle: read-only report, no router, no /api.
  createRoot(container).render(
    <StrictMode>
      <ShareReport />
      <Toasts />
    </StrictMode>,
  );
} else {
  createRoot(container).render(
    <StrictMode>
      <App />
      <Toasts />
    </StrictMode>,
  );
}
