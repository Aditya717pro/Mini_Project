import { useEffect, useMemo, useRef, useState, type FormEvent } from 'react';
import { Link, useSearchParams } from 'react-router-dom';
import { ArrowRight, Database, Search, X } from 'lucide-react';
import { AccessBadge, Badge, Button, Card, CardHeader, EmptyState, PageHeader, StatusBadge } from '../components/ui';
import { useDemo } from '../store/DemoStore';
import { formatDate, formatNumber } from '../lib/format';
import type { Dataset } from '../types';

const matchesDataset = (dataset: Dataset, term: string) => {
  const needle = term.trim().toLowerCase();
  if (!needle) return false;
  return [dataset.title, dataset.id, dataset.description, dataset.domain, ...(dataset.tags ?? [])]
    .join(' ')
    .toLowerCase()
    .includes(needle);
};

export const BrowseDatasets = () => {
  const { datasets } = useDemo();
  const [searchParams, setSearchParams] = useSearchParams();
  const [query, setQuery] = useState(() => searchParams.get('q') ?? '');
  const [submittedQuery, setSubmittedQuery] = useState(() => searchParams.get('q') ?? '');
  const [suggestionsOpen, setSuggestionsOpen] = useState(false);
  const fieldRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLInputElement>(null);

  const openDatasets = useMemo(
    () => datasets.filter((dataset) => dataset.access === 'Open' && dataset.status === 'Available'),
    [datasets],
  );

  useEffect(() => {
    const term = searchParams.get('q') ?? '';
    setQuery(term);
    setSubmittedQuery(term);
  }, [searchParams]);

  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      if (fieldRef.current && !fieldRef.current.contains(event.target as Node)) setSuggestionsOpen(false);
    };
    document.addEventListener('mousedown', handleClickOutside);
    return () => document.removeEventListener('mousedown', handleClickOutside);
  }, []);

  const suggestions = useMemo(() => {
    const term = query.trim().toLowerCase();
    if (!term) return [];
    return openDatasets
      .filter((dataset) => matchesDataset(dataset, term))
      .sort((a, b) => {
        const aStarts = a.title.toLowerCase().startsWith(term) ? 0 : 1;
        const bStarts = b.title.toLowerCase().startsWith(term) ? 0 : 1;
        return aStarts - bStarts || a.title.localeCompare(b.title);
      })
      .slice(0, 6);
  }, [openDatasets, query]);

  const results = useMemo(() => {
    const term = submittedQuery.trim().toLowerCase();
    if (!term) return [];
    return openDatasets
      .filter((dataset) => matchesDataset(dataset, term))
      .sort((a, b) => a.title.localeCompare(b.title));
  }, [openDatasets, submittedQuery]);

  const submitSearch = (event: FormEvent) => {
    event.preventDefault();
    const term = query.trim();
    setSubmittedQuery(term);
    setSuggestionsOpen(false);
    setSearchParams(term ? { q: term } : {});
  };

  const chooseSuggestion = (dataset: Dataset) => {
    setQuery(dataset.title);
    setSubmittedQuery(dataset.title);
    setSuggestionsOpen(false);
    setSearchParams({ q: dataset.title });
  };

  const clearSearch = () => {
    setQuery('');
    setSubmittedQuery('');
    setSuggestionsOpen(false);
    setSearchParams({});
    inputRef.current?.focus();
  };

  return (
    <>
      <PageHeader
        eyebrow="Repository"
        title="Browse datasets"
        description="Search available open datasets as you type, then open the matching records."
        actions={<Link to="/repository" className="inline-link">Full repository <ArrowRight size={13} /></Link>}
      />

      <Card className="browse-search-card">
        <form className="browse-search-form" onSubmit={submitSearch} role="search" data-testid="dataset-search-form">
          <div className="browse-search-field" ref={fieldRef}>
            <Search size={18} />
            <input
              ref={inputRef}
              value={query}
              onChange={(event) => {
                setQuery(event.target.value);
                setSuggestionsOpen(true);
              }}
              onFocus={() => setSuggestionsOpen(true)}
              onKeyDown={(event) => {
                if (event.key === 'Escape') setSuggestionsOpen(false);
              }}
              placeholder="Start typing a dataset name..."
              aria-label="Search open datasets"
              data-testid="dataset-search-input"
            />
            {query ? (
              <button type="button" className="icon-btn" onClick={clearSearch} aria-label="Clear dataset search">
                <X size={14} />
              </button>
            ) : null}
            <Button type="submit">Search</Button>
            {suggestionsOpen && query.trim() ? (
              <div className="dataset-suggestions" role="listbox" data-testid="dataset-suggestions">
                {suggestions.length ? suggestions.map((dataset) => (
                  <button
                    key={dataset.id}
                    type="button"
                    className="dataset-suggestion"
                    role="option"
                    aria-selected={false}
                    data-testid="dataset-suggestion"
                    onClick={() => chooseSuggestion(dataset)}
                  >
                    <Search size={13} />
                    <span className="dataset-suggestion-title">{dataset.title}</span>
                    <span className="dataset-suggestion-meta">{dataset.id}</span>
                  </button>
                )) : (
                  <div className="dataset-suggestion-empty">No matching open datasets</div>
                )}
              </div>
            ) : null}
          </div>
        </form>
      </Card>

      {submittedQuery ? (
        <Card data-testid="dataset-results">
          <CardHeader
            title={`Open datasets matching “${submittedQuery}”`}
            subtitle={`${results.length} available dataset${results.length === 1 ? '' : 's'} found`}
            action={<Badge tone="success">Open access</Badge>}
          />
          {results.length ? (
            <div className="dataset-result-list">
              {results.map((dataset) => (
                <div key={dataset.id} className="dataset-result-row" data-testid="dataset-result">
                  <div className="dataset-result-main">
                    <strong>{dataset.title}</strong>
                    <p>{dataset.description}</p>
                    <div className="dataset-result-meta">
                      <span><Database size={12} /> {dataset.id}</span>
                      <span>{formatNumber(dataset.records)} records</span>
                      <span>{formatDate(dataset.updatedAt || dataset.createdAt)}</span>
                      <AccessBadge access={dataset.access} />
                      <StatusBadge status={dataset.status} />
                    </div>
                  </div>
                  <Link to={`/datasets/${dataset.id}`}>
                    <Button variant="secondary" size="sm">View dataset</Button>
                  </Link>
                </div>
              ))}
            </div>
          ) : (
            <EmptyState
              title="No open datasets match that search"
              description="Try a shorter name, a public ID, or a different clinical domain."
            />
          )}
        </Card>
      ) : (
        <Card>
          <EmptyState
            title="Search open datasets"
            description="Type a few letters to see matching dataset names, then press Search to list the open records."
          />
        </Card>
      )}
    </>
  );
};
