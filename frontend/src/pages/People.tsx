import { useCallback, useEffect, useState } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { Check, UserPlus, Users } from 'lucide-react';
import { Badge, Button, Card, EmptyState, LoadingState, PageHeader, SearchInput } from '../components/ui';
import { api } from '../lib/api';
import { initials } from '../lib/format';
import { useDemo } from '../store/DemoStore';
import type { PublicUserSummary } from '../types';

const PAGE_SIZE = 20;

export const People = () => {
  const { user } = useDemo();
  const [searchParams] = useSearchParams();
  const [query, setQuery] = useState(() => searchParams.get('q') ?? '');
  const [items, setItems] = useState<PublicUserSummary[]>([]);
  const [total, setTotal] = useState(0);
  const [offset, setOffset] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [busyIds, setBusyIds] = useState<string[]>([]);

  useEffect(() => {
    setQuery(searchParams.get('q') ?? '');
  }, [searchParams]);

  const runSearch = useCallback(async (term: string, nextOffset: number, append = false) => {
    setLoading(true);
    setError('');
    try {
      const result = await api.searchUsers(term, PAGE_SIZE, nextOffset);
      setItems((current) => append ? [...current, ...result.items] : result.items);
      setTotal(result.total);
      setOffset(nextOffset + result.items.length);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'User search failed.');
      if (!append) setItems([]);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const term = query.trim();
    if (!term) {
      setItems([]);
      setTotal(0);
      setOffset(0);
      setError('');
      return;
    }
    const timer = window.setTimeout(() => { void runSearch(term, 0); }, 300);
    return () => window.clearTimeout(timer);
  }, [query, runSearch]);

  const toggleFollow = async (item: PublicUserSummary) => {
    setBusyIds((current) => [...current, item.publicUserId]);
    try {
      const result = item.isFollowing
        ? await api.unfollowUser(item.publicUserId)
        : await api.followUser(item.publicUserId);
      setItems((current) => current.map((entry) => entry.publicUserId === item.publicUserId
        ? { ...entry, isFollowing: result.isFollowing, followersCount: result.followersCount }
        : entry));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : 'Follow request failed.');
    } finally {
      setBusyIds((current) => current.filter((id) => id !== item.publicUserId));
    }
  };

  return (
    <>
      <PageHeader
        eyebrow="Community"
        title="People"
        description="Find registered researchers by name or permanent public user ID, then follow them to see their public datasets."
      />
      <Card>
        <div className="people-toolbar" data-testid="people-search">
          <SearchInput
            value={query}
            onChange={setQuery}
            placeholder="Search by name or MDB public ID..."
          />
        </div>
        {error ? <div className="people-error">{error}</div> : null}
        {loading && items.length === 0 ? <LoadingState label="Searching people…" /> : null}
        {!query.trim() ? (
          <EmptyState
            title="Search the MedDataHub community"
            description="Enter a full or partial name, or paste a public user ID such as MDB-8F29A61C."
          />
        ) : null}
        {query.trim() && !loading && items.length === 0 && !error ? (
          <EmptyState title="No people found" description="Try a different name or a complete public user ID." />
        ) : null}
        {items.length > 0 ? (
          <>
            <div className="result-bar">
              <span>{total} user{total === 1 ? '' : 's'} found</span>
            </div>
            <div className="people-list">
              {items.map((item) => {
                const isSelf = item.publicUserId === user.publicUserId;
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
                          onClick={() => { void toggleFollow(item); }}
                        >
                          {item.isFollowing ? 'Following' : 'Follow'}
                        </Button>
                      )}
                    </div>
                  </div>
                );
              })}
            </div>
            {items.length < total ? (
              <div className="people-more">
                <Button variant="secondary" size="sm" disabled={loading} onClick={() => { void runSearch(query.trim(), offset, true); }}>
                  Load more
                </Button>
              </div>
            ) : null}
          </>
        ) : null}
      </Card>
    </>
  );
};
