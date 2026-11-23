import React from 'react';
import { createRoot } from 'react-dom/client';
import App from './TravelApp.jsx';
import AppErrorBoundary from './AppErrorBoundary.jsx';
import './site.css';
import './interface.css';

createRoot(document.getElementById('root')).render(<React.StrictMode><AppErrorBoundary><App /></AppErrorBoundary></React.StrictMode>);

