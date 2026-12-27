import { Suspense, useState, type FormEvent } from 'react';
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import {
  Activity,
  ArrowLeft,
  Bell,
  ClipboardList,
  Database,
  FlaskConical,
  GitCompare,
  Home,
  KeyRound,
  LayoutDashboard,
  LogOut,
  Menu,
  Search,
  Settings,
  ShieldCheck,
  UploadCloud,
  User,
  Workflow,
  X,
} from 'lucide-react';
import { useDemo } from '../store/DemoStore';
import { formatNumber, initials } from '../lib/format';
import { LoadingState, ToastViewport } from '../components/ui';

// `/etl-process` is the standalone ETL Process workspace; `/etl` reviews and governs
// pipeline jobs created by repository uploads. Both are kept with distinct labels.
const etlNavItems = [
  { to: '/etl-process', label: 'ETL Process', icon: Workflow, end: false },
  { to: '/etl', label: 'ETL Job Review', icon: ClipboardList, end: false },
];

const mainNavGroups = [
  {
    label: 'Overview',
    items: [{ to: '/', label: 'Dashboard', icon: LayoutDashboard, end: true }],
  },
  {
    label: 'Data',
    items: [
      { to: '/repository', label: 'My Repository', icon: Database, end: false },
      { to: '/upload', label: 'Upload to Repository', icon: UploadCloud, end: false },
      ...etlNavItems,
      { to: '/synthmed/generated', label: 'Generated Datasets', icon: FlaskConical, end: false },
    ],
  },
  {
    label: 'Governance',
    items: [
      { to: '/access-requests', label: 'Access Requests', icon: KeyRound, end: false },
      { to: '/profile', label: 'Profile', icon: User, end: false },
      { to: '/settings', label: 'Settings', icon: Settings, end: false },
    ],
  },
];

const synthMedNavGroups = [
  {
    label: 'SynthMed',
    items: [
      { to: '/', label: 'Dashboard', icon: LayoutDashboard, end: true },
      { to: '/synthmed', label: 'SynthMed Overview', icon: FlaskConical, end: true },
      { to: '/synthmed/upload', label: 'Upload Source Data', icon: UploadCloud, end: false },
      { to: '/synthmed/generated', label: 'Generated Datasets', icon: FlaskConical, end: false },
      { to: '/synthmed/comparison', label: 'Comparison Dashboard', icon: GitCompare, end: false },
      { to: '/synthmed/evaluation', label: 'Quality & Privacy', icon: ShieldCheck, end: false },
    ],
  },
  {
    label: 'Data & ETL',
    items: etlNavItems,
  },
];

const fallbackBackPath = (pathname: string): string | null => {
  const segments = pathname.split('/').filter(Boolean);
  if (segments.length === 0) return null;
  if (segments[0] === 'settings' && segments.length > 1) return '/settings';
  if (segments[0] === 'datasets') {
    if (segments.length >= 4) return `/datasets/${segments[1]}/versions`;
    if (segments.length === 3) return `/datasets/${segments[1]}`;
    return '/repository';
  }
  if (segments[0] === 'synthmed') {
    if (segments[1] === 'generate') return '/synthmed/upload';
    if (segments[1] === 'generated' && segments.length > 2) return '/synthmed/generated';
    if (segments[1] === 'datasets' && segments.length >= 5) return `/synthmed/datasets/${segments[2]}/versions`;
    if (segments[1] === 'datasets' && segments.length === 4) return '/synthmed/generated';
    if (segments[1] === 'datasets' && segments.length === 3) return `/synthmed/datasets/${segments[2]}/versions`;
    if (segments[1] === 'experiments' && segments.length > 2) return '/synthmed/experiments';
    if (segments[1] === 'comparison' && segments.length > 2) return '/synthmed/comparison';
    return '/synthmed';
  }
  return '/';
};

export const AppLayout = () => {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [peopleSearch, setPeopleSearch] = useState('');
  const { user, role, requests, jobs, datasets, logout } = useDemo();
  const navigate = useNavigate();
  const location = useLocation();
  const inSynthMed = location.pathname.startsWith('/synthmed');
  const activeNavGroups = inSynthMed ? synthMedNavGroups : mainNavGroups;

  const pendingIncoming = requests.filter((request) => request.direction === 'Incoming' && request.status === 'Pending').length;
  const activeJobs = jobs.filter((job) =>
    ['Queued', 'Profiling', 'Review required', 'Approved', 'Processing', 'Running'].includes(job.status),
  ).length;
  const badgeFor = (to: string) => {
    if (to === '/access-requests') return pendingIncoming;
    if (to === '/etl') return activeJobs;
    return 0;
  };

  const submitPeopleSearch = (event: FormEvent) => {
    event.preventDefault();
    navigate(peopleSearch.trim() ? `/people?q=${encodeURIComponent(peopleSearch.trim())}` : '/people');
    setPeopleSearch('');
  };

  const isDashboard = location.pathname === '/';
  const hasPreviousHistory = (window.history.state?.idx ?? 0) > 0;
  const backTarget = isDashboard
    ? null
    : hasPreviousHistory
      ? 'previous page'
      : fallbackBackPath(location.pathname);
  const goBack = () => {
    setSidebarOpen(false);
    if (hasPreviousHistory) {
      navigate(-1);
      return;
    }
    if (backTarget) navigate(backTarget);
  };

  const currentTitle = location.pathname.startsWith('/datasets/')
    ? 'Dataset Details'
    : location.pathname === '/browse-datasets'
      ? 'Browse Datasets'
      : [...activeNavGroups.flatMap((group) => group.items)].find((item) =>
        item.end
          ? location.pathname === item.to
          : location.pathname === item.to || location.pathname.startsWith(`${item.to}/`),
      )?.label ?? 'MedDataHub';

  return (
    <div className={`app-shell ${sidebarOpen ? 'sidebar-expanded' : 'sidebar-collapsed'}`}>
      <div
        className={`sidebar-backdrop ${sidebarOpen ? 'visible' : ''}`}
        onClick={() => setSidebarOpen(false)}
        aria-hidden="true"
      />

      <aside className={`sidebar ${sidebarOpen ? 'open sidebar-open' : ''}`}>
        <div className="sidebar-header">
          <NavLink to="/" className="brand">
            <span className="brand-icon">
              <Activity size={20} />
            </span>
            <div className="brand-text">
              <span className="brand-title">MedDataHub</span>
              <span className="brand-subtitle">RESEARCH DATA PLATFORM</span>
            </div>
          </NavLink>
          <button
            type="button"
            className="icon-btn sidebar-close"
            onClick={() => setSidebarOpen(false)}
            aria-label="Close navigation"
          >
            <X size={18} />
          </button>
        </div>

        <nav className="sidebar-nav">
          {activeNavGroups.map((group) => (
            <div key={group.label} className="nav-group">
              <span className="nav-group-label">{group.label}</span>
              {group.items.map((item) => {
                const Icon = item.icon;
                const count = badgeFor(item.to);
                return (
                  <NavLink
                    key={item.to}
                    to={item.to}
                    end={item.end}
                    className={({ isActive }) => `nav-item ${isActive ? 'nav-item-active' : ''}`}
                    onClick={() => setSidebarOpen(false)}
                  >
                    <Icon size={18} />
                    <span>{item.label}</span>
                    {count > 0 ? <span className="nav-badge">{count}</span> : null}
                  </NavLink>
                );
              })}
            </div>
          ))}
        </nav>

        <div className="sidebar-footer">
          <div className="demo-strip">
            <span className="demo-dot" />
            Demo environment · synthetic data
          </div>
          <NavLink to="/settings" className="sidebar-user">
            <div className="avatar">{initials(user.name)}</div>
            <div className="sidebar-user-text">
              <strong>{user.name}</strong>
              <span>{role}</span>
            </div>
            <Settings size={15} />
          </NavLink>
        </div>
      </aside>

      <div className="main">
        <header className="topbar">
          <button
            type="button"
            className="icon-btn menu-btn"
            onClick={() => setSidebarOpen((prev) => !prev)}
            aria-label="Toggle navigation"
          >
            <Menu size={20} />
          </button>
          <div className="topbar-nav-controls">
            <button
              type="button"
              className="icon-btn topbar-back"
              onClick={goBack}
              disabled={!backTarget}
              title={backTarget ? `Back to ${backTarget}` : 'No previous step'}
              aria-label="Back to previous step"
              data-testid="global-back-button"
            >
              <ArrowLeft size={18} />
            </button>
            <button
              type="button"
              className="icon-btn topbar-home"
              onClick={() => {
                setSidebarOpen(false);
                navigate('/');
              }}
              disabled={location.pathname === '/'}
              title="Return to dashboard"
              aria-label="Return to dashboard"
              data-testid="global-home-button"
            >
              <Home size={18} />
            </button>
          </div>
          <span className="topbar-title">{currentTitle}</span>

          <form className="topbar-search" onSubmit={submitPeopleSearch} role="search" aria-label="Search people" data-testid="topbar-people-search">
            <Search size={16} />
            <input
              value={peopleSearch}
              onChange={(event) => setPeopleSearch(event.target.value)}
              placeholder="Search people by name or public ID…"
              aria-label="Search people"
              data-testid="topbar-people-search-input"
            />
            <kbd>↵</kbd>
          </form>

          <div className="topbar-right">
            <div className="topbar-dataset-tools">
              <button
                type="button"
                className="topbar-stat topbar-stat-link"
                title="Datasets you have and can access"
                onClick={() => {
                  setSidebarOpen(false);
                  navigate('/repository');
                }}
                data-testid="topbar-dataset-count"
              >
                <Database size={14} />
                {formatNumber(datasets.length)} datasets
              </button>
              <button
                type="button"
                className="topbar-browse"
                onClick={() => {
                  setSidebarOpen(false);
                  navigate('/browse-datasets');
                }}
                data-testid="topbar-browse-datasets"
              >
                Browse datasets
              </button>
            </div>
            <button className="icon-btn bell" onClick={() => navigate('/access-requests')} aria-label="Pending access requests">
              <Bell size={18} />
              {pendingIncoming > 0 ? <span className="bell-dot">{pendingIncoming}</span> : null}
            </button>
            <div className="user-menu">
              <NavLink to="/profile" className="user-chip" aria-label="User profile" data-testid="nav-profile">
                <div className="avatar avatar-sm">{initials(user.name)}</div>
                <div className="user-chip-text">
                  <strong>{user.name.replace(/^(Dr\.|Prof\.)\s/, '')}</strong>
                  <span>{role}</span>
                </div>
              </NavLink>
              <div className="user-menu-dropdown" role="menu" aria-label="Account menu">
                <NavLink to="/profile" className="user-menu-item" role="menuitem">
                  <User size={15} />
                  <span>Profile</span>
                </NavLink>
                <button type="button" className="user-menu-item" role="menuitem" onClick={logout}>
                  <LogOut size={15} />
                  <span>Sign out</span>
                </button>
              </div>
            </div>
          </div>
        </header>

        <main className="page">
          <Suspense
            fallback={
              <div className="page-loading">
                <LoadingState label="Loading view…" />
              </div>
            }
          >
            <Outlet />
          </Suspense>
        </main>
      </div >
      <ToastViewport />
    </div >
  );
};
