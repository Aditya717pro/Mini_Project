import { Suspense, useEffect, useRef, useState, type FormEvent } from 'react';
import { NavLink, Outlet, useLocation, useNavigate } from 'react-router-dom';
import {
  Activity,
  BadgeCheck,
  Bell,
  BrainCircuit,
  Check,
  Database,
  FileText,
  FlaskConical,
  GitCompare,
  KeyRound,
  LayoutDashboard,
  LogOut,
  Menu,
  Monitor,
  Moon,
  Search,
  Settings,
  Sun,
  ShieldCheck,
  UploadCloud,
  User,
  Users,
  Workflow,
  X,
} from 'lucide-react';
import { useDemo } from '../store/DemoStore';
import { formatNumber, initials } from '../lib/format';
import { LoadingState, ToastViewport } from '../components/ui';
import type { ThemeMode } from '../types';

const THEME_OPTIONS: { value: ThemeMode; label: string; icon: typeof Monitor }[] = [
  { value: 'default', label: 'Default (System)', icon: Monitor },
  { value: 'light', label: 'Light', icon: Sun },
  { value: 'dark', label: 'Dark', icon: Moon },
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
      { to: '/synthmed/generated', label: 'Generated Datasets', icon: FlaskConical, end: false },
    ],
  },
  {
    label: 'Assessment',
    items: [
      { to: '/etl', label: 'ETL Processing', icon: Workflow, end: false },
      { to: '/quality', label: 'Data Quality', icon: BadgeCheck, end: false },
      { to: '/readiness', label: 'AI Readiness', icon: BrainCircuit, end: false },
      { to: '/representativeness', label: 'Representativeness', icon: Users, end: false },
    ],
  },
  {
    label: 'Governance',
    items: [
      { to: '/access-requests', label: 'Access Requests', icon: KeyRound, end: false },
      { to: '/reports', label: 'Research Reports', icon: FileText, end: false },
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
];

export const AppLayout = () => {
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [peopleSearch, setPeopleSearch] = useState('');
  const [themeMenuOpen, setThemeMenuOpen] = useState(false);
  const themeMenuRef = useRef<HTMLDivElement>(null);
  const { user, role, theme, setTheme, requests, jobs, datasets, logout } = useDemo();
  const navigate = useNavigate();
  const location = useLocation();
  const inSynthMed = location.pathname.startsWith('/synthmed');
  const activeNavGroups = inSynthMed ? synthMedNavGroups : mainNavGroups;

  useEffect(() => {
    if (!themeMenuOpen) return;
    const handleClickOutside = (event: MouseEvent) => {
      if (themeMenuRef.current && !themeMenuRef.current.contains(event.target as Node)) {
        setThemeMenuOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === 'Escape') setThemeMenuOpen(false);
    };
    document.addEventListener('mousedown', handleClickOutside);
    document.addEventListener('keydown', handleKeyDown);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
      document.removeEventListener('keydown', handleKeyDown);
    };
  }, [themeMenuOpen]);

  const ActiveThemeIcon = THEME_OPTIONS.find((option) => option.value === theme)?.icon ?? Monitor;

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

  const currentTitle = location.pathname.startsWith('/datasets/')
    ? 'Dataset Details'
    : location.pathname === '/browse-datasets'
      ? 'Browse Datasets'
      : [...activeNavGroups.flatMap((group) => group.items)].find((item) =>
        item.end ? location.pathname === item.to : location.pathname.startsWith(item.to),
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
              <span className="topbar-stat" title="Datasets visible to you">
                <Database size={14} />
                {formatNumber(datasets.length)} datasets
              </span>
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
            <div className="theme-menu" ref={themeMenuRef}>
              <button
                type="button"
                className={`icon-btn theme-trigger ${themeMenuOpen ? 'icon-btn-active' : ''}`}
                onClick={() => setThemeMenuOpen((open) => !open)}
                aria-label="Change theme"
                aria-haspopup="menu"
                aria-expanded={themeMenuOpen}
                title={`Theme: ${theme === 'default' ? 'Default (System)' : theme}`}
              >
                <ActiveThemeIcon size={18} />
              </button>
              {themeMenuOpen ? (
                <div className="theme-dropdown" role="menu" aria-label="Theme options">
                  {THEME_OPTIONS.map((option) => {
                    const Icon = option.icon;
                    const active = theme === option.value;
                    return (
                      <button
                        key={option.value}
                        type="button"
                        role="menuitemradio"
                        aria-checked={active}
                        className={`theme-dropdown-item ${active ? 'active' : ''}`}
                        onClick={() => {
                          setTheme(option.value);
                          setThemeMenuOpen(false);
                        }}
                      >
                        <Icon size={15} />
                        <span>{option.label}</span>
                        {active ? <Check size={14} className="theme-check" /> : null}
                      </button>
                    );
                  })}
                </div>
              ) : null}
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
