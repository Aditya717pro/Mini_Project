import { useEffect, useMemo, useRef, useState, type ChangeEvent, type FormEvent, type PointerEvent as ReactPointerEvent } from 'react';
import { Link } from 'react-router-dom';
import {
  Activity,
  BookMarked,
  BookOpen,
  Check,
  Copy,
  Database,
  Eye,
  FlaskConical,
  KeyRound,
  LogOut,
  Mail,
  MapPin,
  Package,
  Pencil,
  Phone,
  Plus,
  Trash2,
  UploadCloud,
  UserMinus,
  UserPlus,
  Users,
  Workflow,
} from 'lucide-react';
import { useDemo } from '../store/DemoStore';
import { Badge, Button, LoadingState, Modal } from '../components/ui';
import { api } from '../lib/api';
import { formatNumber, initials } from '../lib/format';
import type { PublicUserProfile, PublicUserSummary, UserListPage } from '../types';

// Standard "head and half torso" profile avatar
const StandardUserAvatar = () => (
  <svg
    viewBox="0 0 120 120"
    className="gh-avatar-svg"
    style={{
      width: '100%',
      height: '100%',
      borderRadius: '50%',
      background: 'linear-gradient(135deg, #0b2545 0%, #0f766e 100%)',
    }}
    aria-label="User avatar"
  >
    <defs>
      <linearGradient id="avatarGrad" x1="0%" y1="0%" x2="100%" y2="100%">
        <stop offset="0%" stopColor="#ffffff" />
        <stop offset="100%" stopColor="#7dd3fc" />
      </linearGradient>
    </defs>
    {/* Head */}
    <circle cx="60" cy="46" r="23" fill="url(#avatarGrad)" />
    {/* Shoulders & Torso */}
    <path
      d="M22,108 C22,86 38,76 60,76 C82,76 98,86 98,108 C98,114 94,116 88,116 L32,116 C26,116 22,114 22,108 Z"
      fill="url(#avatarGrad)"
    />
  </svg>
);

const formatColor = (format: string) => {
  const upper = (format || '').toUpperCase();
  if (upper === 'CSV') return '#0b2545';
  if (upper === 'JSON') return '#123a6b';
  if (upper === 'XLSX') return '#33547d';
  return '#64748b';
};

const CROP_CANVAS_SIZE = 320;
const OUTPUT_AVATAR_SIZE = 256;

export const Profile = () => {
  const { user, updateProfile, datasets, synthSources, synthGenerated, jobs, requests, logout } = useDemo();
  const pictureKey = `app_profile_picture_${user.publicUserId || 'current'}`;

  // Active tab state
  const [activeTab, setActiveTab] = useState<'overview' | 'repositories' | 'packages'>('overview');

  // Profile fields state
  const [name, setName] = useState(user.name || '');
  const [bio, setBio] = useState(() => user.bio || localStorage.getItem('app_profile_bio') || '');
  const [publicProfile, setPublicProfile] = useState<PublicUserProfile | null>(null);
  const [copied, setCopied] = useState(false);
  const [relationTab, setRelationTab] = useState<'followers' | 'following' | null>(null);
  const [relationPage, setRelationPage] = useState<UserListPage | null>(null);
  const [relationLoading, setRelationLoading] = useState(false);
  const [relationError, setRelationError] = useState('');
  const [relationBusyIds, setRelationBusyIds] = useState<string[]>([]);
  const [location, setLocation] = useState(() => localStorage.getItem('app_profile_location') || '');
  const [organisation, setOrganisation] = useState(user.organisation || '');
  const [title, setTitle] = useState(user.title || 'student');
  const [phone, setPhone] = useState(user.phone || '');
  const [profilePicture, setProfilePicture] = useState(() => localStorage.getItem(pictureKey) || '');
  const [avatarMenuOpen, setAvatarMenuOpen] = useState(false);
  const [picturePreviewOpen, setPicturePreviewOpen] = useState(false);
  const [pictureError, setPictureError] = useState('');
  const [cropSource, setCropSource] = useState('');
  const [cropOpen, setCropOpen] = useState(false);
  const [cropCenter, setCropCenter] = useState({ x: CROP_CANVAS_SIZE / 2, y: CROP_CANVAS_SIZE / 2 });
  const [cropRadius, setCropRadius] = useState(64);
  const fileInputRef = useRef<HTMLInputElement>(null);
  const avatarMenuRef = useRef<HTMLDivElement>(null);
  const cropImageRef = useRef<HTMLImageElement | null>(null);
  const cropCanvasRef = useRef<HTMLCanvasElement>(null);
  const cropDragRef = useRef<{ startX: number; startY: number; originX: number; originY: number } | null>(null);

  const getCropGeometry = () => {
    const image = cropImageRef.current;
    if (!image || !image.naturalWidth || !image.naturalHeight) return null;
    const scale = Math.min(CROP_CANVAS_SIZE / image.naturalWidth, CROP_CANVAS_SIZE / image.naturalHeight);
    const width = image.naturalWidth * scale;
    const height = image.naturalHeight * scale;
    return {
      scale,
      width,
      height,
      offsetX: (CROP_CANVAS_SIZE - width) / 2,
      offsetY: (CROP_CANVAS_SIZE - height) / 2,
    };
  };

  const clampCropCenter = (center: { x: number; y: number }) => {
    const geometry = getCropGeometry();
    if (!geometry) return center;
    const minX = geometry.offsetX + cropRadius;
    const maxX = geometry.offsetX + geometry.width - cropRadius;
    const minY = geometry.offsetY + cropRadius;
    const maxY = geometry.offsetY + geometry.height - cropRadius;
    return {
      x: Math.min(maxX, Math.max(minX, center.x)),
      y: Math.min(maxY, Math.max(minY, center.y)),
    };
  };

  useEffect(() => {
    setProfilePicture(localStorage.getItem(pictureKey) || '');
    setPictureError('');
  }, [pictureKey]);

  useEffect(() => {
    if (!user.publicUserId) return;
    let active = true;
    api.getPublicUser(user.publicUserId)
      .then((result) => { if (active) setPublicProfile(result); })
      .catch(() => { if (active) setPublicProfile(null); });
    return () => { active = false; };
  }, [user.publicUserId]);

  useEffect(() => {
    if (!relationTab || !user.publicUserId) return;
    let active = true;
    setRelationLoading(true);
    setRelationError('');
    const load = relationTab === 'followers'
      ? api.getFollowers(user.publicUserId, 100)
      : api.getFollowing(user.publicUserId, 100);
    load
      .then((result) => { if (active) setRelationPage(result); })
      .catch((caught: unknown) => {
        if (active) setRelationError(caught instanceof Error ? caught.message : 'This list could not be loaded.');
      })
      .finally(() => { if (active) setRelationLoading(false); });
    return () => { active = false; };
  }, [relationTab, user.publicUserId]);

  useEffect(() => {
    if (!avatarMenuOpen) return;
    const handleOutside = (event: MouseEvent) => {
      if (avatarMenuRef.current && !avatarMenuRef.current.contains(event.target as Node)) {
        setAvatarMenuOpen(false);
      }
    };
    document.addEventListener('mousedown', handleOutside);
    return () => document.removeEventListener('mousedown', handleOutside);
  }, [avatarMenuOpen]);

  useEffect(() => {
    if (!cropOpen) return;
    const canvas = cropCanvasRef.current;
    const image = cropImageRef.current;
    const context = canvas?.getContext('2d');
    const geometry = getCropGeometry();
    if (!canvas || !image || !context || !geometry) return;
    context.clearRect(0, 0, canvas.width, canvas.height);
    context.drawImage(image, geometry.offsetX, geometry.offsetY, geometry.width, geometry.height);
    context.save();
    context.beginPath();
    context.rect(0, 0, canvas.width, canvas.height);
    context.arc(cropCenter.x, cropCenter.y, cropRadius, 0, Math.PI * 2);
    context.fillStyle = 'rgba(2, 6, 23, 0.58)';
    context.fill('evenodd');
    context.beginPath();
    context.arc(cropCenter.x, cropCenter.y, cropRadius, 0, Math.PI * 2);
    context.strokeStyle = '#ffffff';
    context.lineWidth = 2;
    context.setLineDash([7, 5]);
    context.stroke();
    context.restore();
  }, [cropOpen, cropSource, cropCenter, cropRadius]);

  // Edit Modal State
  const [isEditModalOpen, setIsEditModalOpen] = useState(false);
  const [saving, setSaving] = useState(false);

  // App repository items (actual datasets from THIS APP)
  const appRepos = useMemo(() => {
    const list: Array<{
      id: string;
      title: string;
      link: string;
      badge: string;
      tone: 'success' | 'purple' | 'info' | 'neutral';
      description: string;
      format: string;
      type: string;
      records: number;
    }> = [];

    // Repository datasets
    datasets.forEach((d) => {
      list.push({
        id: `repo-${d.id}`,
        title: d.title,
        link: `/datasets/${d.id}`,
        badge: d.access,
        tone: d.access === 'Open' ? 'success' : 'purple',
        description: d.description,
        format: d.format,
        type: 'Repository dataset',
        records: d.records,
      });
    });

    // Generated synthetic datasets
    synthGenerated.forEach((g) => {
      list.push({
        id: `synth-${g.id}`,
        title: g.datasetName,
        link: `/synthmed/generated/${g.id}`,
        badge: 'Synthetic',
        tone: 'purple',
        description: `Synthetic cohort generated using CTGAN on ${g.sourceDatasetName}.`,
        format: g.fileFormat,
        type: 'Synthetic cohort',
        records: g.recordCount,
      });
    });

    // Uploaded source datasets
    synthSources.forEach((s) => {
      list.push({
        id: `source-${s.id}`,
        title: s.datasetName,
        link: `/synthmed/upload`,
        badge: 'Source',
        tone: 'info',
        description: s.description || `Original source file: ${s.originalFilename}`,
        format: s.fileFormat,
        type: 'Source dataset',
        records: 0,
      });
    });

    return list;
  }, [datasets, synthGenerated, synthSources]);

  // Pinned items (top 6 actual datasets from the app)
  const pinnedRepos = useMemo(() => appRepos.slice(0, 6), [appRepos]);

  const handleSaveProfile = async (e: FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      await updateProfile({
        fullName: name.trim(),
        phoneNumber: phone.trim(),
        bio: bio.trim(),
        organisation: organisation.trim(),
        title: title.trim(),
      });
      localStorage.setItem('app_profile_bio', bio.trim());
      localStorage.setItem('app_profile_location', location.trim());
      setIsEditModalOpen(false);
    } catch {
      // notification handled in DemoStore
    } finally {
      setSaving(false);
    }
  };

  const storePicture = (dataUrl: string) => {
    try {
      localStorage.setItem(pictureKey, dataUrl);
      setProfilePicture(dataUrl);
      setPictureError('');
      setAvatarMenuOpen(false);
      return true;
    } catch {
      setPictureError('That image is too large. Choose a smaller image.');
      return false;
    }
  };

  const closeCrop = () => {
    setCropOpen(false);
    setCropSource('');
    setCropCenter({ x: CROP_CANVAS_SIZE / 2, y: CROP_CANVAS_SIZE / 2 });
    setCropRadius(64);
    setPictureError('');
    cropImageRef.current = null;
    cropDragRef.current = null;
  };

  const handlePictureChange = (event: ChangeEvent<HTMLInputElement>) => {
    const file = event.target.files?.[0];
    event.target.value = '';
    if (!file) return;
    if (!file.type.startsWith('image/')) {
      setPictureError('Choose an image file.');
      setAvatarMenuOpen(false);
      return;
    }
    if (file.size > 12 * 1024 * 1024) {
      setPictureError('Choose an image smaller than 12 MB.');
      setAvatarMenuOpen(false);
      return;
    }
    const reader = new FileReader();
    reader.onload = () => {
      if (typeof reader.result !== 'string') return;
      const image = new Image();
      image.onload = () => {
        cropImageRef.current = image;
        const scale = Math.min(CROP_CANVAS_SIZE / image.naturalWidth, CROP_CANVAS_SIZE / image.naturalHeight);
        setCropRadius(Math.min(image.naturalWidth * scale, image.naturalHeight * scale) * 0.4);
        setCropCenter({ x: CROP_CANVAS_SIZE / 2, y: CROP_CANVAS_SIZE / 2 });
        setCropSource(reader.result as string);
        setPictureError('');
        setAvatarMenuOpen(false);
        setCropOpen(true);
      };
      image.onerror = () => {
        cropImageRef.current = null;
        setPictureError('The image could not be read.');
        setAvatarMenuOpen(false);
      };
      image.src = reader.result;
    };
    reader.onerror = () => {
      setPictureError('The image could not be read.');
      setAvatarMenuOpen(false);
    };
    reader.readAsDataURL(file);
  };

  const handleCropPointerDown = (event: ReactPointerEvent<HTMLCanvasElement>) => {
    const canvas = cropCanvasRef.current;
    if (!canvas) return;
    const rect = canvas.getBoundingClientRect();
    const scale = CROP_CANVAS_SIZE / rect.width;
    const center = clampCropCenter({
      x: (event.clientX - rect.left) * scale,
      y: (event.clientY - rect.top) * scale,
    });
    setCropCenter(center);
    event.currentTarget.setPointerCapture(event.pointerId);
    cropDragRef.current = {
      startX: event.clientX,
      startY: event.clientY,
      originX: center.x,
      originY: center.y,
    };
  };

  const handleCropPointerMove = (event: ReactPointerEvent<HTMLCanvasElement>) => {
    const drag = cropDragRef.current;
    const canvas = cropCanvasRef.current;
    if (!drag || !canvas) return;
    const scale = CROP_CANVAS_SIZE / canvas.getBoundingClientRect().width;
    setCropCenter(clampCropCenter({
      x: drag.originX + (event.clientX - drag.startX) * scale,
      y: drag.originY + (event.clientY - drag.startY) * scale,
    }));
  };

  const handleCropPointerUp = (event: ReactPointerEvent<HTMLCanvasElement>) => {
    if (!cropDragRef.current) return;
    cropDragRef.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  };

  const applyCrop = () => {
    const image = cropImageRef.current;
    const geometry = getCropGeometry();
    if (!image || !geometry || !cropSource) return;
    const output = document.createElement('canvas');
    output.width = OUTPUT_AVATAR_SIZE;
    output.height = OUTPUT_AVATAR_SIZE;
    const outputContext = output.getContext('2d');
    if (!outputContext) return;
    const sourceScale = 1 / geometry.scale;
    const cropSize = cropRadius * 2 * sourceScale;
    outputContext.fillStyle = '#ffffff';
    outputContext.fillRect(0, 0, output.width, output.height);
    outputContext.drawImage(
      image,
      (cropCenter.x - cropRadius - geometry.offsetX) * sourceScale,
      (cropCenter.y - cropRadius - geometry.offsetY) * sourceScale,
      cropSize,
      cropSize,
      0,
      0,
      output.width,
      output.height,
    );
    if (storePicture(output.toDataURL('image/jpeg', 0.9))) closeCrop();
  };

  const removePicture = () => {
    localStorage.removeItem(pictureKey);
    setProfilePicture('');
    setPictureError('');
    setAvatarMenuOpen(false);
  };

  const openRelations = (tab: 'followers' | 'following') => {
    setRelationPage(null);
    setRelationError('');
    setRelationTab(tab);
  };

  const closeRelations = () => {
    setRelationTab(null);
    setRelationPage(null);
    setRelationError('');
    setRelationBusyIds([]);
  };

  const toggleRelationFollow = async (item: PublicUserSummary) => {
    setRelationBusyIds((current) => [...current, item.publicUserId]);
    setRelationError('');
    try {
      const result = item.isFollowing
        ? await api.unfollowUser(item.publicUserId)
        : await api.followUser(item.publicUserId);
      const delta = result.isFollowing === item.isFollowing ? 0 : (result.isFollowing ? 1 : -1);
      if (delta !== 0) {
        setPublicProfile((current) => current ? {
          ...current,
          followingCount: Math.max(0, current.followingCount + delta),
        } : current);
      }
      setRelationPage((page) => {
        if (!page) return page;
        if (relationTab === 'following' && !result.isFollowing) {
          return {
            ...page,
            items: page.items.filter((entry) => entry.publicUserId !== item.publicUserId),
            total: Math.max(0, page.total - 1),
          };
        }
        return {
          ...page,
          items: page.items.map((entry) => entry.publicUserId === item.publicUserId
            ? { ...entry, isFollowing: result.isFollowing, followersCount: result.followersCount }
            : entry),
        };
      });
    } catch (caught) {
      setRelationError(caught instanceof Error ? caught.message : 'Follow request failed.');
    } finally {
      setRelationBusyIds((current) => current.filter((id) => id !== item.publicUserId));
    }
  };

  const removeFollower = async (item: PublicUserSummary) => {
    setRelationBusyIds((current) => [...current, item.publicUserId]);
    setRelationError('');
    try {
      const result = await api.removeFollower(item.publicUserId);
      setRelationPage((page) => page ? {
        ...page,
        items: page.items.filter((entry) => entry.publicUserId !== item.publicUserId),
        total: Math.max(0, page.total - 1),
      } : page);
      setPublicProfile((current) => current ? { ...current, followersCount: result.followersCount } : current);
    } catch (caught) {
      setRelationError(caught instanceof Error ? caught.message : 'Follower could not be removed.');
    } finally {
      setRelationBusyIds((current) => current.filter((id) => id !== item.publicUserId));
    }
  };

  const copyPublicId = async () => {
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(user.publicUserId);
      } else {
        const textarea = document.createElement('textarea');
        textarea.value = user.publicUserId;
        textarea.style.position = 'fixed';
        textarea.style.opacity = '0';
        document.body.appendChild(textarea);
        textarea.select();
        document.execCommand('copy');
        textarea.remove();
      }
      setCopied(true);
      window.setTimeout(() => setCopied(false), 1600);
    } catch {
      setCopied(false);
    }
  };

  return (
    <div className="gh-page">
      {/* Sub-navigation Tabs */}
      <nav className="gh-tabs-nav" aria-label="User profile navigation">
        <div className="gh-tabs-inner">
          <button
            type="button"
            className={`gh-tab ${activeTab === 'overview' ? 'gh-tab-active' : ''}`}
            onClick={() => setActiveTab('overview')}
          >
            <BookOpen size={16} />
            <span>Overview</span>
          </button>
          <button
            type="button"
            className={`gh-tab ${activeTab === 'repositories' ? 'gh-tab-active' : ''}`}
            onClick={() => setActiveTab('repositories')}
          >
            <BookMarked size={16} />
            <span>Repositories</span>
            <span className="gh-counter-badge">{appRepos.length}</span>
          </button>
          <button
            type="button"
            className={`gh-tab ${activeTab === 'packages' ? 'gh-tab-active' : ''}`}
            onClick={() => setActiveTab('packages')}
          >
            <Package size={16} />
            <span>Packages</span>
          </button>
        </div>
      </nav>

      <div className="gh-profile-container">
        {/* Left Column: Profile Sidebar */}
        <aside className="gh-profile-sidebar">
          <div className="gh-avatar-wrapper" ref={avatarMenuRef}>
            <div className="gh-avatar-circle">
              {profilePicture ? (
                <img src={profilePicture} alt={`${name}'s profile`} className="gh-avatar-image" />
              ) : (
                <StandardUserAvatar />
              )}
            </div>
            <button
              type="button"
              className="gh-avatar-edit"
              onClick={() => setAvatarMenuOpen((open) => !open)}
              aria-label="Edit profile picture"
              aria-haspopup="menu"
              aria-expanded={avatarMenuOpen}
            >
              <Pencil size={16} />
            </button>
            {avatarMenuOpen ? (
              <div className="gh-avatar-menu" role="menu" aria-label="Profile picture options">
                <button
                  type="button"
                  role="menuitem"
                  onClick={() => {
                    setPicturePreviewOpen(true);
                    setAvatarMenuOpen(false);
                  }}
                >
                  <Eye size={15} />
                  <span>View profile</span>
                </button>
                <button type="button" role="menuitem" onClick={() => fileInputRef.current?.click()}>
                  <Pencil size={15} />
                  <span>Update picture</span>
                </button>
                <button type="button" role="menuitem" disabled={!profilePicture} onClick={removePicture}>
                  <Trash2 size={15} />
                  <span>Remove picture</span>
                </button>
                {pictureError ? <span className="gh-avatar-menu-error">{pictureError}</span> : null}
              </div>
            ) : null}
            <input
              ref={fileInputRef}
              type="file"
              accept="image/*"
              className="gh-hidden-file-input"
              onChange={handlePictureChange}
              aria-label="Upload profile picture"
            />
          </div>

          {/* User Names */}
          <div className="gh-names-block">
            <h1 className="gh-full-name">{name}</h1>
            {user.publicUserId ? (
              <button
                type="button"
                className="gh-public-id"
                onClick={() => { void copyPublicId(); }}
                aria-label="Copy ID"
              >
                <span>{user.publicUserId}</span>
                <span className="copy-id-label">{copied ? 'Copied' : 'Copy ID'}</span>
                {copied ? <Check size={13} /> : <Copy size={13} />}
              </button>
            ) : null}
          </div>

          {bio ? <p className="gh-bio">{bio}</p> : null}

          {/* Edit Profile Button */}
          <button
            type="button"
            className="gh-btn gh-btn-edit-profile"
            onClick={() => setIsEditModalOpen(true)}
          >
            Edit profile
          </button>

          {/* Follower Stats */}
          <div className="gh-followers-line">
            <Users size={16} className="gh-meta-icon" />
            <button
              type="button"
              className="gh-follow-stat gh-follow-stat-btn"
              onClick={() => openRelations('followers')}
            >
              <strong>{publicProfile?.followersCount ?? 0}</strong> followers
            </button>
            <span className="gh-dot-sep">·</span>
            <button
              type="button"
              className="gh-follow-stat gh-follow-stat-btn"
              onClick={() => openRelations('following')}
            >
              <strong>{publicProfile?.followingCount ?? 0}</strong> following
            </button>
          </div>

          {/* User Meta Information (signup details only) */}
          <div className="gh-meta-list">
            {location ? (
              <div className="gh-meta-item">
                <MapPin size={16} className="gh-meta-icon" />
                <span>{location}</span>
              </div>
            ) : null}

            {user.email ? (
              <div className="gh-meta-item">
                <Mail size={16} className="gh-meta-icon" />
                <a href={`mailto:${user.email}`} className="gh-link">{user.email}</a>
              </div>
            ) : null}

            {phone || user.phone ? (
              <div className="gh-meta-item">
                <Phone size={16} className="gh-meta-icon" />
                <span>{phone || user.phone}</span>
              </div>
            ) : null}

            <button type="button" className="gh-meta-signout" onClick={logout}>
              <LogOut size={16} className="gh-meta-icon" />
              <span>Sign out</span>
            </button>
          </div>
        </aside>

        {/* Right Column: Main Content */}
        <main className="gh-profile-main">
          {activeTab === 'overview' && (
            <>
              {/* Repositories from THIS APP (Popular repositories section) */}
              <section className="gh-section">
                <div className="gh-section-header">
                  <h2 className="gh-section-title">Repositories &amp; Datasets</h2>
                  <button
                    type="button"
                    className="gh-link-action"
                    onClick={() => setActiveTab('repositories')}
                  >
                    View all ({appRepos.length})
                  </button>
                </div>

                {pinnedRepos.length === 0 ? (
                  <div className="gh-empty-tab">
                    <Database size={36} className="muted" />
                    <h3>No datasets uploaded yet</h3>
                    <p className="muted">Upload your first source dataset or intake research data.</p>
                    <Link to="/synthmed/upload">
                      <Button variant="primary" size="sm" icon={<UploadCloud size={14} />}>
                        Upload source dataset
                      </Button>
                    </Link>
                  </div>
                ) : (
                  <div className="gh-pinned-grid">
                    {pinnedRepos.map((repo) => (
                      <div key={repo.id} className="gh-pinned-card">
                        <div>
                          <div className="gh-card-header">
                            <Link to={repo.link} className="gh-repo-name">
                              {repo.title}
                            </Link>
                            <Badge tone={repo.tone}>
                              {repo.badge}
                            </Badge>
                          </div>

                          <p className="gh-repo-description">
                            {repo.description || 'No description provided.'}
                          </p>
                        </div>

                        <div className="gh-repo-footer">
                          <span className="gh-repo-language">
                            <span
                              className="gh-lang-dot"
                              style={{ backgroundColor: formatColor(repo.format) }}
                            />
                            <span>{repo.format || 'CSV'}</span>
                          </span>
                          {repo.records > 0 ? (
                            <span className="muted small">{formatNumber(repo.records)} records</span>
                          ) : (
                            <span className="muted small">{repo.type}</span>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>
                )}
              </section>

              {/* Recent Platform Activity Timeline (Heatmap plot completely removed) */}
              <section className="gh-section">
                <div className="gh-section-header">
                  <h2 className="gh-section-title">Recent Activity</h2>
                </div>

                <div className="gh-activity-timeline" style={{ marginTop: 0 }}>
                  <div className="gh-timeline-month">
                    <div className="gh-timeline-header">
                      <span className="gh-month-badge">November 2026</span>
                      <span className="gh-timeline-line" />
                    </div>

                    <ul className="gh-activity-list">
                      {synthGenerated.length > 0 && (
                        <li className="gh-activity-item">
                          <FlaskConical size={16} className="gh-activity-icon" />
                          <div>
                            <strong>Generated {synthGenerated.length} synthetic dataset(s)</strong>
                            <div className="gh-activity-repos">
                              {synthGenerated.map((g) => g.datasetName).join(', ')}
                            </div>
                          </div>
                        </li>
                      )}

                      {synthSources.length > 0 && (
                        <li className="gh-activity-item">
                          <UploadCloud size={16} className="gh-activity-icon" />
                          <div>
                            <strong>Uploaded {synthSources.length} source file(s)</strong>
                            <div className="gh-activity-repos">
                              {synthSources.map((s) => s.datasetName).join(', ')}
                            </div>
                          </div>
                        </li>
                      )}

                      {jobs.length > 0 && (
                        <li className="gh-activity-item">
                          <Workflow size={16} className="gh-activity-icon" />
                          <div>
                            <strong>Processed {jobs.length} ETL pipeline jobs</strong>
                            <span className="muted small"> · Verified schema and data profiles</span>
                          </div>
                        </li>
                      )}

                      {requests.length > 0 && (
                        <li className="gh-activity-item">
                          <KeyRound size={16} className="gh-activity-icon" />
                          <div>
                            <strong>{requests.length} access request(s) recorded</strong>
                          </div>
                        </li>
                      )}

                      <li className="gh-activity-item">
                        <Activity size={16} className="gh-activity-icon" />
                        <div>
                          <strong>{datasets.length} research dataset(s) active in repository</strong>
                        </div>
                      </li>
                    </ul>
                  </div>
                </div>
              </section>
            </>
          )}

          {activeTab === 'repositories' && (
            <section className="gh-section">
              <div className="gh-section-header">
                <h2 className="gh-section-title">Repositories &amp; Datasets ({appRepos.length})</h2>
                <div style={{ display: 'flex', gap: '8px' }}>
                  <Link to="/synthmed/upload">
                    <Button variant="secondary" size="sm" icon={<UploadCloud size={14} />}>
                      Upload source
                    </Button>
                  </Link>
                  <Link to="/upload">
                    <Button variant="primary" size="sm" icon={<Plus size={14} />}>
                      Intake dataset
                    </Button>
                  </Link>
                </div>
              </div>

              <div className="gh-repos-list">
                {appRepos.length === 0 ? (
                  <div className="gh-empty-tab">
                    <Database size={36} className="muted" />
                    <h3>No datasets available</h3>
                    <p className="muted">Upload or intake datasets to view them in your repository list.</p>
                  </div>
                ) : (
                  appRepos.map((repo) => (
                    <div key={repo.id} className="gh-repo-row">
                      <div className="gh-repo-main">
                        <div className="gh-card-header">
                          <Link to={repo.link} className="gh-repo-name">
                            {repo.title}
                          </Link>
                          <Badge tone={repo.tone}>
                            {repo.badge}
                          </Badge>
                        </div>
                        <p className="gh-repo-description">
                          {repo.description || 'No description provided.'}
                        </p>
                        <div className="gh-repo-footer">
                          <span className="gh-repo-language">
                            <span
                              className="gh-lang-dot"
                              style={{ backgroundColor: formatColor(repo.format) }}
                            />
                            <span>{repo.format || 'CSV'}</span>
                          </span>
                          {repo.records > 0 ? (
                            <span className="muted small">{formatNumber(repo.records)} records</span>
                          ) : (
                            <span className="muted small">{repo.type}</span>
                          )}
                        </div>
                      </div>
                    </div>
                  ))
                )}
              </div>
            </section>
          )}

          {activeTab === 'packages' && (
            <div className="gh-empty-tab">
              <Package size={36} className="muted" />
              <h3>Synthetic Models &amp; Packages</h3>
              <p className="muted">SDV CTGAN, TVAE and GaussianCopula model configurations trained on your datasets.</p>
            </div>
          )}
        </main>
      </div>

      {/* Edit Profile Modal (NO GitHub URLs) */}
      <Modal
        open={isEditModalOpen}
        title="Edit profile"
        subtitle="Update your profile details across MedDataHub"
        onClose={() => setIsEditModalOpen(false)}
        footer={
          <>
            <Button variant="secondary" onClick={() => setIsEditModalOpen(false)}>
              Cancel
            </Button>
            <Button variant="primary" disabled={saving} onClick={handleSaveProfile}>
              {saving ? 'Saving…' : 'Save profile'}
            </Button>
          </>
        }
      >
        <form onSubmit={handleSaveProfile} className="form-grid">
          <div className="field">
            <label className="field-label" htmlFor="edit-name">Full name</label>
            <input
              id="edit-name"
              className="input"
              value={name}
              onChange={(e) => setName(e.target.value)}
              placeholder="Enter your full name"
              required
            />
          </div>

          <div className="field">
            <label className="field-label" htmlFor="edit-bio">Bio</label>
            <textarea
              id="edit-bio"
              className="textarea"
              rows={3}
              value={bio}
              onChange={(e) => setBio(e.target.value)}
              placeholder="Tell others about your research interests"
            />
          </div>

          <div className="field">
            <label className="field-label" htmlFor="edit-location">City</label>
            <input
              id="edit-location"
              className="input"
              value={location}
              onChange={(e) => setLocation(e.target.value)}
              placeholder="Enter your city"
            />
          </div>

          <div className="field">
            <label className="field-label" htmlFor="edit-org">Organisation</label>
            <input
              id="edit-org"
              className="input"
              value={organisation}
              onChange={(e) => setOrganisation(e.target.value)}
              placeholder="Enter your organisation"
            />
          </div>

          <div className="field">
            <label className="field-label" htmlFor="edit-title">Job title / designation</label>
            <input
              id="edit-title"
              className="input"
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="e.g. Student / Researcher"
            />
          </div>

          <div className="field">
            <label className="field-label" htmlFor="edit-phone">Phone number</label>
            <input
              id="edit-phone"
              className="input"
              value={phone}
              onChange={(e) => setPhone(e.target.value)}
              placeholder="+91..."
            />
          </div>
        </form>
      </Modal>

      <Modal
        open={picturePreviewOpen}
        title="Profile"
        subtitle={name}
        onClose={() => setPicturePreviewOpen(false)}
        footer={
          <Button variant="secondary" onClick={() => setPicturePreviewOpen(false)}>
            Close
          </Button>
        }
      >
        <div className="gh-picture-preview">
          {profilePicture ? (
            <img src={profilePicture} alt={`${name}'s profile`} className="gh-picture-preview-image" />
          ) : (
            <StandardUserAvatar />
          )}
        </div>
        {user.publicUserId ? (
          <Link to={`/users/${user.publicUserId}`} className="gh-link-action gh-picture-profile-link">
            Open public profile
          </Link>
        ) : null}
      </Modal>

      <Modal
        open={cropOpen}
        title="Crop profile picture"
        subtitle="Move the circle over the full picture"
        onClose={closeCrop}
        footer={
          <>
            <Button variant="secondary" onClick={closeCrop}>
              Cancel
            </Button>
            <Button onClick={applyCrop} disabled={!cropSource}>
              Set picture
            </Button>
          </>
        }
      >
        <div className="gh-crop-stage">
          <canvas
            ref={cropCanvasRef}
            width={CROP_CANVAS_SIZE}
            height={CROP_CANVAS_SIZE}
            className="gh-crop-canvas"
            onPointerDown={handleCropPointerDown}
            onPointerMove={handleCropPointerMove}
            onPointerUp={handleCropPointerUp}
            onPointerCancel={handleCropPointerUp}
            aria-label="Crop profile picture"
          />
        </div>
        <p className="gh-crop-hint">Drag anywhere on the picture to move the circle.</p>
        {pictureError ? <p className="gh-crop-error">{pictureError}</p> : null}
      </Modal>

      <Modal
        open={relationTab !== null}
        title={relationTab === 'following' ? 'Following' : 'Followers'}
        subtitle={relationTab === 'following' ? 'People you follow' : 'People following you'}
        onClose={closeRelations}
        wide
        footer={
          <Button variant="secondary" onClick={closeRelations}>
            Close
          </Button>
        }
      >
        {relationLoading ? <LoadingState label="Loading people…" /> : null}
        {relationError ? <div className="people-error">{relationError}</div> : null}
        {!relationLoading && relationPage && relationPage.items.length === 0 ? (
          <p className="field-hint">
            {relationTab === 'following' ? 'You are not following anyone yet.' : 'No one is following you yet.'}
          </p>
        ) : null}
        {relationPage && relationPage.items.length > 0 ? (
          <div className="people-list">
            {relationPage.items.map((item) => {
              const busy = relationBusyIds.includes(item.publicUserId);
              return (
                <div key={item.publicUserId} className="people-row">
                  <Link to={`/users/${item.publicUserId}`} className="people-avatar" aria-label={`Open ${item.fullName}'s profile`}>
                    {initials(item.fullName)}
                  </Link>
                  <div className="people-info">
                    <Link to={`/users/${item.publicUserId}`} className="people-name">{item.fullName}</Link>
                    <span className="people-id">{item.publicUserId}</span>
                    {item.bio ? <p className="people-bio">{item.bio}</p> : null}
                  </div>
                  <div className="people-actions">
                    {relationTab === 'followers' ? (
                      <>
                        {item.isFollowing ? (
                          <Button
                            variant="secondary"
                            size="sm"
                            disabled={busy}
                            icon={<Check size={14} />}
                            onClick={() => { void toggleRelationFollow(item); }}
                          >
                            Following
                          </Button>
                        ) : (
                          <Button
                            variant="primary"
                            size="sm"
                            disabled={busy}
                            icon={<UserPlus size={14} />}
                            onClick={() => { void toggleRelationFollow(item); }}
                          >
                            Follow back
                          </Button>
                        )}
                        <Button
                          variant="ghost"
                          size="sm"
                          disabled={busy}
                          icon={<UserMinus size={14} />}
                          onClick={() => { void removeFollower(item); }}
                        >
                          Remove
                        </Button>
                      </>
                    ) : (
                      <Button
                        variant="secondary"
                        size="sm"
                        disabled={busy}
                        icon={<UserMinus size={14} />}
                        onClick={() => { void toggleRelationFollow(item); }}
                      >
                        Unfollow
                      </Button>
                    )}
                  </div>
                </div>
              );
            })}
          </div>
        ) : null}
      </Modal>
    </div>
  );
};
