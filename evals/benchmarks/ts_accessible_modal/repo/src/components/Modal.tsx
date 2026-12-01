import React from 'react';

interface ModalProps {
  title: string;
  onClose: () => void;
  children: React.ReactNode;
}

export function Modal({ title, onClose, children }: ModalProps) {
  return (
    <div className="fixed inset-0 bg-black/50 flex items-center justify-center">
      <div className="w-[900px] h-[700px] bg-white p-8">
        <div className="flex justify-between">
          <h2>{title}</h2>
          <div onClick={onClose}>X</div>
        </div>
        <div>{children}</div>
      </div>
    </div>
  );
}
