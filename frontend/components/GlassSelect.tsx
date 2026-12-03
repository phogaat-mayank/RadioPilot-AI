"use client";

import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type KeyboardEvent as ReactKeyboardEvent,
  type ReactNode,
} from "react";
import { createPortal } from "react-dom";
import { Check, ChevronDown, Search, X } from "lucide-react";

export type GlassSelectOption<T extends string | number> = {
  value: T;
  label: string;
  icon?: ReactNode;
};

type Props<T extends string | number> = {
  value: T;
  onChange: (value: T) => void;
  options: Array<GlassSelectOption<T>>;
  placeholder?: string;
  className?: string;
  disabled?: boolean;
  size?: "sm" | "md";
  searchable?: boolean;
  menuMinWidth?: number;
  ariaLabel?: string;
  nested?: boolean;
};

type MenuCoords = {
  top?: number;
  bottom?: number;
  left: number;
  width: number;
  openUp: boolean;
  maxListHeight: number;
};

const CLOSE_ANIMATION_MS = 190;
const NO_SCROLL_ITEM_LIMIT = 8;

export default function GlassSelect<T extends string | number>({
  value,
  onChange,
  options,
  placeholder = "Select...",
  className = "",
  disabled = false,
  size = "md",
  searchable,
  menuMinWidth,
  ariaLabel,
  nested = false,
}: Props<T>) {
  const [isOpen, setIsOpen] = useState(false);
  const [isRendered, setIsRendered] = useState(false);
  const [isClosing, setIsClosing] = useState(false);
  const [mounted, setMounted] = useState(false);
  const [searchQuery, setSearchQuery] = useState("");
  const [highlightedIndex, setHighlightedIndex] = useState<number>(-1);
  const [menuCoords, setMenuCoords] = useState<MenuCoords | null>(null);

  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const scrollContainerRef = useRef<HTMLDivElement>(null);
  const searchInputRef = useRef<HTMLInputElement>(null);
  const closeTimerRef = useRef<number | null>(null);

  const isSearchable = searchable ?? options.length >= 10;
  const isCompact = size === "sm";

  useEffect(() => {
    setMounted(true);
    return () => {
      if (closeTimerRef.current !== null) {
        window.clearTimeout(closeTimerRef.current);
      }
    };
  }, []);

  const filteredOptions = useMemo(() => {
    if (!searchQuery.trim()) return options;
    const q = searchQuery.toLowerCase().trim();
    return options.filter((opt) => opt.label.toLowerCase().includes(q));
  }, [options, searchQuery]);

  const selectedIndex = filteredOptions.findIndex((opt) => opt.value === value);
  const selectedOption = options.find((opt) => opt.value === value);
  const needsScroll = filteredOptions.length > NO_SCROLL_ITEM_LIMIT;

  const computeMenuCoords = useCallback((): MenuCoords | null => {
    const trigger = triggerRef.current;
    if (!trigger) return null;
    const rect = trigger.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const desiredWidth = Math.max(rect.width, menuMinWidth ?? 0);
    const width = Math.min(desiredWidth, Math.max(120, vw - 24));
    const left = Math.max(12, Math.min(rect.left, vw - width - 12));
    const spaceBelow = vh - rect.bottom - 12;
    const spaceAbove = rect.top - 12;
    const rowHeight = isCompact ? 34 : 40;
    const estHeight = Math.min(288, Math.max(1, filteredOptions.length) * rowHeight + 20 + (isSearchable ? 44 : 0));
    const openUp = spaceBelow < estHeight && spaceAbove > spaceBelow;
    const searchOffset = isSearchable ? 48 : 12;
    const available = openUp ? spaceAbove : spaceBelow;
    const maxListHeight = Math.max(120, Math.min(280, available - searchOffset));

    if (openUp) {
      const bottom = Math.max(12, Math.min(vh - rect.top + 8, vh - estHeight - 12));
      return { bottom, left, width, openUp: true, maxListHeight };
    }
    const top = Math.max(12, Math.min(rect.bottom + 8, vh - estHeight - 12));
    return { top, left, width, openUp: false, maxListHeight };
  }, [filteredOptions.length, isCompact, isSearchable, menuMinWidth]);

  const openMenu = useCallback(() => {
    if (disabled) return;
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    }
    const coords = computeMenuCoords();
    if (coords) {
      setMenuCoords(coords);
    }
    setHighlightedIndex(-1);
    setIsClosing(false);
    setIsRendered(true);
    setIsOpen(true);
  }, [computeMenuCoords, disabled]);

  const closeMenu = useCallback(() => {
    if (!isOpen && !isRendered) return;
    setIsOpen(false);
    setIsClosing(true);
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current);
    }
    closeTimerRef.current = window.setTimeout(() => {
      setIsRendered(false);
      setIsClosing(false);
      setHighlightedIndex(-1);
      setSearchQuery("");
      closeTimerRef.current = null;
    }, CLOSE_ANIMATION_MS);
  }, [isOpen, isRendered]);

  const toggleMenu = useCallback(() => {
    if (disabled) return;
    if (isOpen) {
      closeMenu();
    } else {
      openMenu();
    }
  }, [closeMenu, disabled, isOpen, openMenu]);

  // Synchronize search reset & selected scroll offset when opening
  useEffect(() => {
    if (!isOpen) return;
    setHighlightedIndex(-1);
    setSearchQuery("");
    const coords = computeMenuCoords();
    if (coords) {
      setMenuCoords(coords);
    }
    if (needsScroll) {
      requestAnimationFrame(() => {
        if (scrollContainerRef.current && selectedIndex > 0) {
          const items = scrollContainerRef.current.querySelectorAll<HTMLElement>("[data-select-item]");
          const target = items[selectedIndex];
          if (target) {
            scrollContainerRef.current.scrollTop = Math.max(0, target.offsetTop - 40);
          }
        }
      });
    }
  }, [isOpen]); // eslint-disable-line react-hooks/exhaustive-deps

  // Keep fixed popover smoothly aligned during scroll/resize for dynamic liquid refraction
  useEffect(() => {
    if (!isRendered) return;
    const handleReposition = (event: Event) => {
      if (event.type === "scroll" && menuRef.current && menuRef.current.contains(event.target as Node)) {
        return;
      }
      const coords = computeMenuCoords();
      if (coords) {
        setMenuCoords(coords);
      }
    };
    window.addEventListener("resize", handleReposition);
    window.addEventListener("scroll", handleReposition, true);
    return () => {
      window.removeEventListener("resize", handleReposition);
      window.removeEventListener("scroll", handleReposition, true);
    };
  }, [computeMenuCoords, isRendered]);

  // Close when clicking outside both trigger container and portaled menu
  useEffect(() => {
    if (!isOpen) return;
    const handleClickOutside = (event: MouseEvent) => {
      const target = event.target as Node;
      if (
        containerRef.current?.contains(target) ||
        menuRef.current?.contains(target)
      ) {
        return;
      }
      closeMenu();
    };
    document.addEventListener("mousedown", handleClickOutside);
    return () => document.removeEventListener("mousedown", handleClickOutside);
  }, [closeMenu, isOpen]);

  const handleSelect = (val: T) => {
    onChange(val);
    closeMenu();
  };

  const scrollToHighlighted = (index: number) => {
    const container = scrollContainerRef.current;
    if (!container || !needsScroll) return;
    const items = container.querySelectorAll<HTMLElement>("[data-select-item]");
    const target = items[index];
    if (!target) return;

    const itemTop = target.offsetTop;
    const itemBottom = itemTop + target.offsetHeight;
    const containerTop = container.scrollTop;
    const containerBottom = containerTop + container.clientHeight;

    if (itemTop < containerTop) {
      container.scrollTo({ top: Math.max(0, itemTop - 6), behavior: "smooth" });
    } else if (itemBottom > containerBottom) {
      container.scrollTo({ top: itemBottom - container.clientHeight + 6, behavior: "smooth" });
    }
  };

  const handleKeyDown = (e: ReactKeyboardEvent<HTMLDivElement>) => {
    if (disabled) return;

    if (!isOpen) {
      if (e.key === "Enter" || e.key === " " || e.key === "ArrowDown" || e.key === "ArrowUp") {
        e.preventDefault();
        openMenu();
      }
      return;
    }

    switch (e.key) {
      case "Escape":
      case "Tab":
        e.preventDefault();
        e.stopPropagation();
        closeMenu();
        break;
      case "ArrowDown":
        e.preventDefault();
        setHighlightedIndex((prev) => {
          const base = prev < 0 ? Math.max(0, selectedIndex) : prev;
          const next = base + 1 < filteredOptions.length ? base + 1 : 0;
          scrollToHighlighted(next);
          return next;
        });
        break;
      case "ArrowUp":
        e.preventDefault();
        setHighlightedIndex((prev) => {
          const base = prev < 0 ? Math.max(0, selectedIndex) : prev;
          const next = base - 1 >= 0 ? base - 1 : filteredOptions.length - 1;
          scrollToHighlighted(next);
          return next;
        });
        break;
      case "Home":
        e.preventDefault();
        setHighlightedIndex(0);
        scrollToHighlighted(0);
        break;
      case "End":
        e.preventDefault();
        setHighlightedIndex(filteredOptions.length - 1);
        scrollToHighlighted(filteredOptions.length - 1);
        break;
      case "Enter":
      case " ":
        if (e.target === searchInputRef.current && e.key === " ") {
          return;
        }
        e.preventDefault();
        if (highlightedIndex >= 0 && highlightedIndex < filteredOptions.length) {
          handleSelect(filteredOptions[highlightedIndex].value);
        }
        break;
    }
  };

  const menuNode =
    mounted && isRendered && menuCoords ? (
      <div
        ref={menuRef}
        data-glass-nested-select={nested ? "true" : undefined}
        onKeyDown={handleKeyDown}
        onMouseDown={(e) => e.stopPropagation()}
        onClick={(e) => e.stopPropagation()}
        style={{
          top: menuCoords.top,
          bottom: menuCoords.bottom,
          left: menuCoords.left,
          width: menuCoords.width,
        }}
        className={`z-[9999] rounded-[26px] liquid-dropdown-menu liquid-dropdown-portal ${
          menuCoords.openUp ? "liquid-dropdown-menu-up" : ""
        } ${isClosing ? "liquid-dropdown-menu-closing" : ""}`}
      >
        {/* Seamless Glass Search Pill for large lists */}
        {isSearchable && (
          <div className="relative z-10 px-2 pt-2 pb-1">
            <div className="relative flex items-center">
              <Search size={13} className="pointer-events-none absolute left-3 text-slate-300/80" />
              <input
                ref={searchInputRef}
                type="text"
                value={searchQuery}
                onChange={(e) => {
                  setSearchQuery(e.target.value);
                  setHighlightedIndex(-1);
                }}
                onClick={(e) => e.stopPropagation()}
                placeholder="Filter options..."
                className="w-full rounded-full border border-white/20 bg-white/[0.08] py-1.5 pl-8 pr-7 text-xs text-white placeholder-slate-300/70 transition hover:bg-white/[0.13] focus:border-white/45 focus:bg-white/[0.16] focus:outline-none"
              />
              {searchQuery && (
                <button
                  type="button"
                  onClick={(e) => {
                    e.stopPropagation();
                    setSearchQuery("");
                    setHighlightedIndex(-1);
                  }}
                  aria-label="Clear filter"
                  className="absolute right-2.5 text-slate-300 hover:text-white"
                >
                  <X size={12} />
                </button>
              )}
            </div>
          </div>
        )}

        {/* Option List — Zero scrollbar when compact/short; isolated scroll only for long lists */}
        <div
          ref={scrollContainerRef}
          role="listbox"
          aria-label={ariaLabel ?? placeholder}
          style={needsScroll ? { maxHeight: menuCoords.maxListHeight } : undefined}
          onWheel={needsScroll ? (e) => e.stopPropagation() : undefined}
          onMouseLeave={() => setHighlightedIndex(-1)}
          className={`space-y-1 p-2 ${
            needsScroll ? "overscroll-contain liquid-select-scroll" : "overflow-visible"
          }`}
        >
          {filteredOptions.length === 0 ? (
            <div className="px-3.5 py-2.5 text-center text-xs text-slate-300">
              {searchQuery ? "No matching results" : "No options available"}
            </div>
          ) : (
            filteredOptions.map((option, idx) => {
              const isSelected = option.value === value;
              const isHighlighted = idx === highlightedIndex;

              return (
                <div
                  key={String(option.value)}
                  data-select-item
                  role="option"
                  aria-selected={isSelected}
                  onClick={() => handleSelect(option.value)}
                  onMouseEnter={() => setHighlightedIndex(idx)}
                  className={`flex cursor-pointer items-center justify-between gap-2.5 rounded-full px-3.5 text-xs liquid-dropdown-item ${
                    isCompact ? "py-1.5" : "py-2"
                  } ${
                    isSelected
                      ? "liquid-glass-pill-active font-bold"
                      : isHighlighted
                      ? "liquid-glass-pill-hover text-white"
                      : "text-slate-200 hover:liquid-glass-pill-hover hover:text-white"
                  }`}
                  style={{
                    animationDelay: `${Math.min(idx, 6) * 28}ms`,
                  }}
                >
                  <div className="flex min-w-0 items-center gap-2 truncate">
                    {option.icon}
                    <span className="truncate">{option.label}</span>
                  </div>

                  {isSelected && <Check size={12} className="shrink-0 text-white" />}
                </div>
              );
            })
          )}
        </div>
      </div>
    ) : null;

  return (
    <div
      ref={containerRef}
      onKeyDown={handleKeyDown}
      className={`relative w-full ${isOpen ? "z-50" : "z-10"} ${className}`}
    >
      {/* 3D Liquid Frosted Glass Capsule Trigger */}
      <button
        ref={triggerRef}
        type="button"
        disabled={disabled}
        aria-haspopup="listbox"
        aria-expanded={isOpen}
        aria-label={ariaLabel}
        onClick={toggleMenu}
        className={`group relative flex w-full items-center justify-between gap-2 rounded-full font-medium transition-all duration-300 outline-none liquid-shimmer ${
          isCompact ? "px-3 py-1.5 text-xs" : "px-4 py-2.5 text-xs sm:text-sm"
        } ${
          isOpen
            ? "scale-[1.01] border-[1.5px] border-white/50 shadow-[0_0_0_1px_rgba(255,255,255,0.25),inset_0_2px_2.5px_rgba(255,255,255,0.75),0_14px_36px_-6px_rgba(0,0,0,0.75)]"
            : "border-[1.5px] border-white/22 shadow-[inset_0_1.5px_2px_rgba(255,255,255,0.50),0_10px_24px_-4px_rgba(0,0,0,0.50)] hover:border-white/38 hover:shadow-[inset_0_2px_2.5px_rgba(255,255,255,0.65),0_14px_30px_-4px_rgba(0,0,0,0.65)]"
        } ${
          disabled
            ? "cursor-not-allowed opacity-50"
            : "cursor-pointer hover:-translate-y-0.5 active:translate-y-0.5 active:scale-[0.97]"
        }`}
        style={{
          background:
            "linear-gradient(145deg, rgba(255, 255, 255, 0.18) 0%, rgba(255, 255, 255, 0.03) 45%, rgba(16, 20, 30, 0.24) 100%), rgba(16, 20, 30, 0.32)",
          backdropFilter: "blur(24px) saturate(210%)",
          WebkitBackdropFilter: "blur(24px) saturate(210%)",
        }}
      >
        <div className="flex min-w-0 items-center gap-2 truncate">
          {selectedOption?.icon}
          <span className={`truncate ${selectedOption ? "font-semibold text-white" : "text-slate-400"}`}>
            {selectedOption ? selectedOption.label : placeholder}
          </span>
        </div>

        <ChevronDown
          size={isCompact ? 14 : 16}
          className={`shrink-0 transition-transform duration-[350ms] ease-[cubic-bezier(0.34,1.56,0.64,1)] ${
            isOpen ? "scale-110 rotate-180 text-white" : "text-slate-400 group-hover:text-slate-200"
          }`}
        />
      </button>

      {menuNode && createPortal(menuNode, document.body)}
    </div>
  );
}
