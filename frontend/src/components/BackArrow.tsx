import { ArrowLeft } from 'lucide-react';
import { useNavigate } from 'react-router-dom';

export const useGoBack = () => {
  const navigate = useNavigate();
  return () => {
    const index = (window.history.state as { idx?: number } | null)?.idx ?? 0;
    if (index > 0) navigate(-1);
    else navigate('/');
  };
};

export const BackArrow = ({
  className = 'icon-btn back-arrow',
  label = 'Go back',
}: {
  className?: string;
  label?: string;
}) => {
  const goBack = useGoBack();
  return (
    <button
      type="button"
      className={className}
      onClick={goBack}
      aria-label={label}
      title={label}
      data-testid="back-arrow"
    >
      <ArrowLeft size={18} />
    </button>
  );
};
