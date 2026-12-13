import { useState } from 'react';
import { Film, ImageIcon } from 'lucide-react';

interface MediaPreviewProps {
  mediaPath: string | null;
  alt: string;
  compact?: boolean;
}

export function MediaPreview({ mediaPath, alt, compact = false }: MediaPreviewProps) {
  const [failed, setFailed] = useState(false);

  if (!mediaPath || failed) {
    return (
      <div
        className={`flex flex-col items-center justify-center bg-slate-100 border border-slate-200 rounded-lg text-slate-500 ${
          compact ? 'h-28 px-3' : 'h-44 px-4'
        }`}
      >
        <ImageIcon className="w-5 h-5 mb-1.5 text-slate-400" />
        <span className="text-xs text-center leading-snug">
          {mediaPath ? 'Creative asset unavailable' : 'Text-only creative (no media attachment)'}
        </span>
      </div>
    );
  }

  const normalized = mediaPath.startsWith('media/')
    ? `/dataset/${mediaPath}`
    : `/dataset/media/${mediaPath}`;
  const isVideo = /\.(mp4|webm|mov)$/i.test(normalized);

  if (isVideo) {
    return (
      <div className="relative bg-slate-950 rounded-lg overflow-hidden border border-slate-200">
        <video
          src={normalized}
          controls
          preload="metadata"
          onError={() => setFailed(true)}
          className={`w-full object-contain bg-slate-950 ${compact ? 'h-36' : 'h-52'}`}
        />
        <div className="px-2.5 py-1.5 bg-slate-900 text-slate-200 text-xs flex items-center justify-between gap-2">
          <span className="flex items-center gap-1.5 truncate">
            <Film className="w-3.5 h-3.5 shrink-0 text-slate-400" />
            <span className="truncate font-mono">{mediaPath.split('/').pop()}</span>
          </span>
          <span className="text-slate-400 shrink-0">MP4 Video</span>
        </div>
      </div>
    );
  }

  return (
    <div className="bg-slate-100 rounded-lg overflow-hidden border border-slate-200">
      <img
        src={normalized}
        alt={alt}
        referrerPolicy="no-referrer"
        onError={() => setFailed(true)}
        className={`w-full object-cover ${compact ? 'h-36' : 'h-52'}`}
      />
    </div>
  );
}
