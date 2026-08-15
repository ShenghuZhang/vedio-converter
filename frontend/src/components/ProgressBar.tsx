
interface ProgressBarProps {
  progress: number;
  status: string;
}

export function ProgressBar({ progress, status }: ProgressBarProps) {
  const percentage = Math.min(Math.max(progress * 100, 0), 100);

  const getStatusColor = () => {
    switch (status) {
      case 'error':
      case 'cancelled':
        return 'bg-red-500';
      case 'ready':
        return 'bg-green-500';
      case 'transcoding':
      case 'preparing':
        return 'bg-blue-500';
      default:
        return 'bg-gray-400';
    }
  };

  return (
    <div className="w-full">
      <div className="h-2 w-full bg-gray-200 rounded-full overflow-hidden">
        <div
          className={`h-full ${getStatusColor()} transition-all duration-300`}
          style={{ width: `${percentage}%` }}
        />
      </div>
      <div className="mt-1 text-xs text-gray-500 text-right">
        {percentage.toFixed(0)}%
      </div>
    </div>
  );
}

