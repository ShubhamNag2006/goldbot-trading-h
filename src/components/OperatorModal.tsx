import { useState } from 'react';
import { X } from 'lucide-react';

interface OperatorModalProps {
  open: boolean;
  title: string;
  description: string;
  confirmLabel: string;
  destructive?: boolean;
  requirePasscode?: boolean;
  onConfirm: (passcode: string) => void;
  onClose: () => void;
}

export function OperatorModal({
  open,
  title,
  description,
  confirmLabel,
  destructive = false,
  requirePasscode = false,
  onConfirm,
  onClose,
}: OperatorModalProps) {
  const [passcode, setPasscode] = useState('');

  if (!open) return null;

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/70 p-4">
      <div className="w-full max-w-md rounded-lg border border-[#2B3A50] bg-[#101722] p-6">
        <div className="flex items-start justify-between gap-4">
          <h2 className="font-display text-lg font-semibold text-[#E6ECF5]">{title}</h2>
          <button
            type="button"
            onClick={onClose}
            className="text-[#64748B] hover:text-[#E6ECF5]"
            aria-label="Close modal"
          >
            <X className="h-5 w-5" />
          </button>
        </div>
        <p className="mt-2 text-sm text-[#93A1B5] leading-relaxed">{description}</p>

        {requirePasscode && (
          <div className="mt-4">
            <label htmlFor="op-passcode" className="block text-xs font-medium text-[#93A1B5] mb-1.5">
              Operator Passcode
            </label>
            <input
              id="op-passcode"
              type="password"
              value={passcode}
              onChange={(e) => setPasscode(e.target.value)}
              placeholder="Enter operator passcode"
              className="w-full rounded-md border border-[#2B3A50] bg-[#0B0F17] px-3 py-2 text-sm text-[#E6ECF5] focus:outline-none focus:border-[#C9A24B]"
            />
          </div>
        )}

        <div className="mt-6 flex items-center justify-end gap-3">
          <button
            type="button"
            onClick={onClose}
            className="px-4 py-2 text-xs font-medium text-[#CBD5E1] border border-[#2B3A50] rounded-md hover:bg-[#172133]"
          >
            Cancel
          </button>
          <button
            type="button"
            onClick={() => {
              onConfirm(passcode);
              setPasscode('');
            }}
            className={`px-4 py-2 text-xs font-medium rounded-md text-white ${
              destructive ? 'bg-[#D14343] hover:bg-[#B83232]' : 'bg-[#22A06B] hover:bg-[#1A8458]'
            }`}
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
