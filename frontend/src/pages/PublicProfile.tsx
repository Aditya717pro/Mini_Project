import { useEffect, useState } from 'react';
import { Link, useParams } from 'react-router-dom';
import {
  CalendarDays,
  Check,
  Copy,
  Database,
  Download,
  UserMinus,
  UserPlus,
  Users,
} from 'lucide-react';
import {
  Badge,
  Button,
  Card,
  CardHeader,
  EmptyState,
  LoadingState,
  PageHeader,
  StepNav,
  Tabs,
} from '../components/ui';
import { api } from '../lib/api';
import { formatDate, formatNumber, initials } from '../lib/format';
import { useDemo } from '../store/DemoStore';
import type {
  PublicDatasetPage,
  PublicUserProfile,
  PublicUserSummary,
  UserListPage,
} from '../types';

export const PublicProfile = () => {
  const { publicUserId = '' } = useParams();
  const { user } = useDemo();
  const [profile, setProfile] = useState<PublicUserProfile | null>(null);
  const [tab, setTab] = useState('datasets');
  const [followers, setFollowers] = useState<UserListPage | null>(null);
  const [following, setFollowing] = useState<UserListPage | null>(null);
  const [datasets, setDatasets] = useState<PublicDatasetPage | null>(null);
  const [loading, setLoading] = useState(true);
  const [busy, setBusy] = useState(false);
  const [busyIds, setBusyIds] = useState<string[]>([]);
  const [copied, setCopied] = useState(false);
  const [error, setError] = useState('');
  const [actionError, setActionError] = useState('');

  useEffect(() => {
    let active = true;
    setLoading(true);
    setError('');
    setProfile(null);
    api.getPublicUser(publicUserId)
      .then((result) => { if (active) setProfile(result); })
      .catch((caught: unknown) => {
        if (active) setError(caught instanceof Error ? caught.message : 'Profile could not be loaded.');
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [publicUserId]);

  useEffect(() => {
    if (!profile || (tab !== 'followers' && tab !== 'following' && tab !== 'datasets')) return;
    let active = true;
    setActionError('');
    if (tab === 'followers') {
      api.getFollowers(profile.publicUserId)
        .then((result) => { if (active) setFollowers(result); })
        .catch((caught: unknown) => { if (active) setActionError(caught instanceof Error ? caught.message : 'Followers could not be loaded.'); });
    } else if (tab === 'following') {
      api.getFollowing(profile.publicUserId)
        .then((result) => { if (active) setFollowing(result); })
        .catch((caught: unknown) => { if (active) setActionError(caught instanceof Error ? caught.message : 'Following could not be loaded.'); });
    } else {
      api.getPublicUserDatasets(profile.publicUserId)
        .then((result) => { if (active) setDatasets(result); })
        .catch((caught: unknown) => { if (active) setActionError(caught instanceof Error ? caught.message : 'Public datasets could not be loaded.'); });
    }
    return () => { active = false; };
  }, [profile, tab]);

  const toggleFollow = async () => {
    if (!profile) return;
    setBusy(true);
    setActionError('');
    try {
      const result = profile.isFollowing
        ? await api.unfollowUser(profile.publicUserId)
        : await api.followUser(profile.publicUserId);
      setProfile((current) => current ? {
        ...current,
        isFollowing: result.isFollowing,
        followersCount: result.followersCount,
      } : current);
    } catch (caught) {
      setActionError(caught instanceof Error ? caught.message : 'Follow request failed.');
    } finally {
      setBusy(false);
    }
  };

  const toggleRelationFollow = async (item: PublicUserSummary) => {
    setBusyIds((current) => [...current, item.publicUserId]);
    setActionError('');
    try {
      const result = item.isFollowing
        ? await api.unfollowUser(item.publicUserId)
        : await api.followUser(item.publicUserId);
      const updatePage = (page: UserListPage | null) => page ? {
        ...page,
        items: page.items.map((entry) => entry.publicUserId === item.publicUserId
          ? { ...entry, isFollowing: result.isFollowing, followersCount: result.followersCount }
          : entry),
      } : page;
      setFollowers(updatePage);
      setFollowing(updatePage);
    } catch (caught) {
      setActionError(caught instanceof Error ? caught.message : 'Follow request failed.');
    } finally {
      setBusyIds((current) => current.filter((id) => id !== item.publicUserId));
    }
  };

  const copyId = async () => {
    if (!profile) return;
    try {
      if (navigator.clipboard?.writeText) {
        await navigator.clipboard.writeText(profile.publicUserId);
      } else {
        const textarea = document.createElement('textarea');
        textarea.value = profile.publicUserId;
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
      setActionError('Clipboard access was blocked by the browser.');
    }
  };

  if (loading) return <LoadingState label="Loading public profile…" />;
  if (error || !profile) {
    return (
      <Card>
        <EmptyState title="Profile unavailable" description={error || 'This public user ID was not found.'} />
      </Card>
    );
  }

  const isSelf = profile.publicUserId.toUpperCase() === user.publicUserId.toUpperCase();
  const tabs = [
    { id: 'datasets', label: 'Public datasets', count: profile.publicDatasetsCount },
    { id: 'followers', label: 'Followers', count: profile.followersCount },
    { id: 'following', label: 'Following', count: profile.followingCount },
  ];

  const userRow = (item: PublicUserSummary) => {
    const isSelf = item.publicUserId.toUpperCase() === user.publicUserId.toUpperCase();
    const busy = busyIds.includes(item.publicUserId);
    return (
      <div key={item.publicUserId} className="people-row">
        <Link to={`/users/${item.publicUserId}`} className="people-avatar" aria-label={`Open ${item.fullName}'s profile`}>
          {initials(item.fullName)}
        </Link>
        <div className="people-info">
          <Link to={`/users/${item.publicUserId}`} className="people-name">{item.fullName}</Link>
          <span className="people-id">{item.publicUserId}</span>
          {item.bio ? <p className="people-bio">{item.bio}</p> : null}
          <div className="people-stats">
            <span><Users size={13} /> {item.followersCount} followers</span>
            <span>{item.followingCount} following</span>
          </div>
        </div>
        <div className="people-actions">
          {isSelf ? <Badge tone="info">You</Badge> : (
            <Button
              variant={item.isFollowing ? 'secondary' : 'primary'}
              size="sm"
              disabled={busy}
              icon={item.isFollowing ? <Check size={14} /> : <UserPlus size={14} />}
              onClick={() => { void toggleRelationFollow(item); }}
            >
              {item.isFollowing ? 'Following' : 'Follow'}
            </Button>
          )}
        </div>
      </div>
    );
  };

  return (
    <>
      <PageHeader
        eyebrow="Public profile"
        title={profile.fullName}
        description={profile.bio || 'MedDataHub contributor'}
        actions={isSelf ? (
          <Link to="/profile"><Button variant="secondary">Edit your profile</Button></Link>
        ) : (
          <Button
            disabled={busy}
            variant={profile.isFollowing ? 'secondary' : 'primary'}
            icon={profile.isFollowing ? <UserMinus size={15} /> : <UserPlus size={15} />}
            onClick={() => { void toggleFollow(); }}
          >
            {profile.isFollowing ? 'Following' : profile.isFollowedByTarget ? 'Follow Back' : 'Follow'}
          </Button>
        )}
      />
      <Card>
        <div className="public-profile-header">
          <div className="public-profile-avatar">{initials(profile.fullName)}</div>
          <div className="public-profile-identity">
            <h2>{profile.fullName}</h2>
            <button
              type="button"
              className="public-profile-id"
              onClick={() => { void copyId(); }}
              aria-label="Copy ID"
            >
              <span>{profile.publicUserId}</span>
              <span className="copy-id-label">{copied ? 'Copied' : 'Copy ID'}</span>
              {copied ? <Check size={14} /> : <Copy size={14} />}
            </button>
            <div className="public-profile-meta">
              <span><Users size={14} /> {profile.followersCount} followers</span>
              <span>{profile.followingCount} following</span>
              <span><Database size={14} /> {profile.publicDatasetsCount} public datasets</span>
              {profile.joinedAt ? <span><CalendarDays size={14} /> Joined {formatDate(profile.joinedAt)}</span> : null}
            </div>
          </div>
        </div>
        {actionError ? <div className="people-error">{actionError}</div> : null}
      </Card>
      <Tabs tabs={tabs} active={tab} onChange={setTab} />
      <StepNav
        steps={tabs}
        active={tab}
        onChange={setTab}
        ariaLabel="Public profile step navigation"
        backTestId="public-profile-step-back"
      />
      {tab === 'datasets' ? (
        <Card>
          <CardHeader title="Public datasets" subtitle="Only datasets this user has marked as Public appear here" />
          {!datasets ? <LoadingState label="Loading datasets…" /> : null}
          {datasets && datasets.items.length === 0 ? (
            <EmptyState title="No public datasets" description="This user does not have any public datasets yet." />
          ) : null}
          {datasets && datasets.items.length > 0 ? (
            <div className="people-list">
              {datasets.items.map((dataset) => (
                <div key={dataset.id} className="people-row">
                  <div className="people-info">
                    <Link to={`/datasets/${dataset.id}`} className="people-name">{dataset.title}</Link>
                    <span className="people-id">{dataset.domain} · {formatNumber(dataset.records)} records · {dataset.columns} columns</span>
                    <p className="people-bio">{dataset.description}</p>
                  </div>
                  <div className="people-actions">
                    <Badge tone={dataset.downloadable ? 'success' : 'warning'}>
                      {dataset.downloadable ? 'Downloadable' : 'Unavailable'}
                    </Badge>
                    {dataset.downloadable ? (
                      <Button
                        size="sm"
                        icon={<Download size={14} />}
                        onClick={() => {
                          void api.downloadDatasetById(dataset.id, dataset.title).catch((caught: unknown) => {
                            setActionError(caught instanceof Error ? caught.message : 'Download failed.');
                          });
                        }}
                      >
                        Download
                      </Button>
                    ) : null}
                  </div>
                </div>
              ))}
            </div>
          ) : null}
        </Card>
      ) : null}
      {tab === 'followers' ? (
        <Card>
          <CardHeader title="Followers" subtitle="Registered users following this profile" />
          {!followers ? <LoadingState label="Loading followers…" /> : null}
          {followers && followers.items.length === 0 ? <EmptyState title="No followers yet" description="Followers will appear here." /> : null}
          {followers && followers.items.length > 0 ? <div className="people-list">{followers.items.map(userRow)}</div> : null}
        </Card>
      ) : null}
      {tab === 'following' ? (
        <Card>
          <CardHeader title="Following" subtitle="Registered users this profile follows" />
          {!following ? <LoadingState label="Loading following…" /> : null}
          {following && following.items.length === 0 ? <EmptyState title="Not following anyone" description="Accounts this user follows will appear here." /> : null}
          {following && following.items.length > 0 ? <div className="people-list">{following.items.map(userRow)}</div> : null}
        </Card>
      ) : null}
    </>
  );
};
