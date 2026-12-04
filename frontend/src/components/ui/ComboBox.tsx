import { useState, useRef, useEffect, useCallback } from 'react';
import { ChevronDown, X } from 'lucide-react';

interface ComboBoxProps {
  options: string[];
  value: string;
  onChange: (value: string) => void;
  onSelect?: (value: string) => void;
  onDelete?: (value: string) => void; // 옵션 삭제 핸들러
  placeholder?: string;
  disabled?: boolean;
  allowCustomInput?: boolean;
  maxOptions?: number;
  className?: string;
  ariaLabel?: string;
}

export function ComboBox({
  options,
  value,
  onChange,
  onSelect,
  onDelete,
  placeholder = '',
  disabled = false,
  allowCustomInput = false,
  maxOptions = 10,
  className = '',
  ariaLabel,
}: ComboBoxProps) {
  const [isOpen, setIsOpen] = useState(false);
  const [inputValue, setInputValue] = useState(value);
  const [activeIndex, setActiveIndex] = useState(-1);
  const inputRef = useRef<HTMLInputElement>(null);
  const listRef = useRef<HTMLUListElement>(null);
  const containerRef = useRef<HTMLDivElement>(null);

  // 입력값이 외부에서 변경된 경우 동기화
  useEffect(() => {
    setInputValue(value);
  }, [value]);

  // 필터링된 옵션
  const filteredOptions = options
    .filter(option => option.toLowerCase().includes(inputValue.toLowerCase()))
    .slice(0, maxOptions);

  // 외부 클릭 감지
  useEffect(() => {
    const handleClickOutside = (event: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        setIsOpen(false);
        setActiveIndex(-1);
      }
    };

    if (isOpen) {
      document.addEventListener('mousedown', handleClickOutside);
      return () => document.removeEventListener('mousedown', handleClickOutside);
    }
  }, [isOpen]);

  // 키보드 네비게이션
  const handleKeyDown = useCallback((e: React.KeyboardEvent) => {
    if (disabled) return;

    switch (e.key) {
      case 'ArrowDown':
        e.preventDefault();
        if (!isOpen) {
          setIsOpen(true);
        } else {
          setActiveIndex(prev =>
            prev < filteredOptions.length - 1 ? prev + 1 : 0
          );
        }
        break;

      case 'ArrowUp':
        e.preventDefault();
        if (isOpen) {
          setActiveIndex(prev =>
            prev > 0 ? prev - 1 : filteredOptions.length - 1
          );
        }
        break;

      case 'Enter':
        e.preventDefault();
        if (isOpen && activeIndex >= 0 && filteredOptions[activeIndex]) {
          handleSelectOption(filteredOptions[activeIndex]);
        } else if (allowCustomInput && inputValue.trim()) {
          handleSelectOption(inputValue.trim());
          setIsOpen(false);
        }
        break;

      case 'Escape':
        setIsOpen(false);
        setActiveIndex(-1);
        inputRef.current?.blur();
        break;

      case 'Tab':
        setIsOpen(false);
        setActiveIndex(-1);
        break;
    }
  }, [disabled, isOpen, activeIndex, filteredOptions, allowCustomInput, inputValue]);

  // 옵션 선택 처리
  const handleSelectOption = (option: string) => {
    setInputValue(option);
    onChange(option);
    onSelect?.(option);
    setIsOpen(false);
    setActiveIndex(-1);
  };

  // 입력값 변경 처리
  const handleInputChange = (e: React.ChangeEvent<HTMLInputElement>) => {
    const newValue = e.target.value;
    setInputValue(newValue);
    setIsOpen(true);
    setActiveIndex(-1);

    if (allowCustomInput) {
      onChange(newValue);
    }
  };

  // 포커스 처리
  const handleInputFocus = () => {
    if (!disabled && options.length > 0) {
      setIsOpen(true);
    }
  };

  // 입력 클리어
  const handleClear = () => {
    setInputValue('');
    onChange('');
    setIsOpen(false);
    inputRef.current?.focus();
  };

  // 드롭다운 토글
  const handleToggle = () => {
    if (disabled) return;
    setIsOpen(!isOpen);
    inputRef.current?.focus();
  };

  return (
    <div ref={containerRef} className={`static ${className}`}>
      <div className="relative">
        <input
          ref={inputRef}
          type="text"
          aria-label={ariaLabel}
          value={inputValue}
          onChange={handleInputChange}
          onKeyDown={handleKeyDown}
          onFocus={handleInputFocus}
          placeholder={placeholder}
          disabled={disabled}
          className={`
            w-full px-3 py-2 pr-10 border border-[var(--wj-border)] rounded-md bg-[var(--wj-surface-solid)]
            focus:outline-none focus:ring-2 focus:ring-[var(--wj-accent)] focus:border-transparent
            disabled:bg-[var(--wj-bg-strong)] disabled:cursor-not-allowed
            transition-all
            ${isOpen ? 'ring-2 ring-[var(--wj-accent)] border-transparent' : ''}
          `}
        />

        {/* 우측 버튼들 */}
        <div className="absolute right-0 top-0 h-full flex items-center pr-1">
          {inputValue && !disabled && (
            <button
              type="button"
              onClick={handleClear}
              className="p-1 hover:bg-[var(--wj-bg-strong)] rounded"
              tabIndex={-1}
            >
              <X className="w-4 h-4 text-[var(--wj-muted)] hover:text-[var(--wj-muted)]" />
            </button>
          )}
          <button
            type="button"
            onClick={handleToggle}
            className="p-1 hover:bg-[var(--wj-bg-strong)] rounded"
            disabled={disabled}
            tabIndex={-1}
          >
            <ChevronDown
              className={`w-4 h-4 text-[var(--wj-muted)] transition-transform ${
                isOpen ? 'rotate-180' : ''
              }`}
            />
          </button>
        </div>
      </div>

      {/* 드롭다운 옵션 */}
      {isOpen && filteredOptions.length > 0 && (
        <ul
          ref={listRef}
          className="fixed z-[9999] bg-[var(--wj-surface-solid)] border border-[var(--wj-border)] rounded-md shadow-lg max-h-60 overflow-auto"
          style={{
            top: `${(containerRef.current?.getBoundingClientRect().bottom ?? 0) + 4}px`,
            left: `${containerRef.current?.getBoundingClientRect().left ?? 0}px`,
            width: `${containerRef.current?.getBoundingClientRect().width ?? 0}px`,
          }}
          role="listbox"
        >
          {filteredOptions.map((option, index) => (
            <li
              key={option}
              role="option"
              aria-selected={index === activeIndex}
              className={`group px-3 py-2 cursor-pointer transition-colors flex items-center justify-between ${
                index === activeIndex
                  ? 'bg-[var(--wj-accent-soft)] text-[var(--wj-accent-strong)]'
                  : 'hover:bg-[var(--wj-surface-solid)]'
              }`}
              onMouseEnter={() => setActiveIndex(index)}
            >
              <span onClick={() => handleSelectOption(option)} className="flex-1">
                {option}
              </span>
              {onDelete && (
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    if (window.confirm(`"${option}"을(를) 삭제하시겠습니까?`)) {
                      onDelete(option);
                    }
                  }}
                  className="ml-2 p-1 opacity-0 group-hover:opacity-100 hover:bg-[var(--wj-danger-bg)] rounded transition-opacity"
                  title="삭제"
                >
                  <X className="w-3 h-3 text-[var(--wj-danger)]" />
                </button>
              )}
            </li>
          ))}
        </ul>
      )}

      {/* 옵션이 없을 때 */}
      {isOpen && filteredOptions.length === 0 && inputValue.trim() && allowCustomInput && (
        <div
          className="fixed z-[9999] bg-[var(--wj-surface-solid)] border border-[var(--wj-border)] rounded-md shadow-lg"
          style={{
            top: `${(containerRef.current?.getBoundingClientRect().bottom ?? 0) + 4}px`,
            left: `${containerRef.current?.getBoundingClientRect().left ?? 0}px`,
            width: `${containerRef.current?.getBoundingClientRect().width ?? 0}px`,
          }}
        >
          <div
            className="px-3 py-2 text-[var(--wj-accent-strong)] cursor-pointer hover:bg-[var(--wj-bg-strong)]"
            onClick={() => handleSelectOption(inputValue.trim())}
          >
            "{inputValue.trim()}" 추가하기
          </div>
        </div>
      )}
    </div>
  );
}