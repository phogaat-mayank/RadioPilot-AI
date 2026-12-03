"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { Calendar, Check, ChevronDown, ChevronLeft, ChevronRight, Clock, X } from "lucide-react";
import GlassSelect from "./GlassSelect";

type Props = {
  value: string; // ISO-like string e.g. "YYYY-MM-DDTHH:mm"
  onChange: (value: string) => void;
  placeholder?: string;
  className?: string;
  disabled?: boolean;
};

type PickerCoords = {
  top?: number;
  bottom?: number;
  left: number;
  width: number;
  openUp: boolean;
};

const CLOSE_ANIMATION_MS = 190;

const pad = (n: number) => n.toString().padStart(2, "0");

const toValueString = (year: number, month: number, day: number, hours: number, minutes: number) =>
  `${year}-${pad(month + 1)}-${pad(day)}T${pad(hours)}:${pad(minutes)}`;

const HOUR_OPTIONS = Array.from({ length: 12 }, (_, i) => ({
  value: i + 1,
  label: `${i + 1}`,
}));

const MINUTE_OPTIONS = Array.from({ length: 60 }, (_, i) => ({
  value: i,
  label: pad(i),
}));

export default function GlassDateTimePicker({
  value,
  onChange,
  placeholder = "Choose date and time...",
  className = "",
  disabled = false,
}: Props) {
  const [isOpen, setIsOpen] = useState(false);
  const [isRendered, setIsRendered] = useState(false);
  const [isClosing, setIsClosing] = useState(false);
  const [mounted, setMounted] = useState(false);
  const [pickerCoords, setPickerCoords] = useState<PickerCoords | null>(null);

  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const menuRef = useRef<HTMLDivElement>(null);
  const closeTimerRef = useRef<number | null>(null);

  useEffect(() => {
    setMounted(true);
    return () => {
      if (closeTimerRef.current !== null) {
        window.clearTimeout(closeTimerRef.current);
      }
    };
  }, []);

  // Parse initial value or default to current date
  const parsedDate = useMemo(() => {
    if (!value) return null;
    const d = new Date(value);
    return isNaN(d.getTime()) ? null : d;
  }, [value]);

  const [currentViewDate, setCurrentViewDate] = useState<Date>(() => parsedDate ?? new Date());
  const [selectedDate, setSelectedDate] = useState<Date | null>(() => parsedDate);

  const initialHour24 = parsedDate ? parsedDate.getHours() : new Date().getHours();
  const initialMinutes = parsedDate ? parsedDate.getMinutes() : 0;

  const [hours12, setHours12] = useState<number>(() => {
    const h = initialHour24 % 12;
    return h === 0 ? 12 : h;
  });
  const [minutes, setMinutes] = useState<number>(() => initialMinutes);
  const [ampm, setAmpm] = useState<"AM" | "PM">(() => (initialHour24 >= 12 ? "PM" : "AM"));

  useEffect(() => {
    if (value) {
      const d = new Date(value);
      if (!isNaN(d.getTime())) {
        setSelectedDate(d);
        setCurrentViewDate(d);
        const h24 = d.getHours();
        const h12 = h24 % 12;
        setHours12(h12 === 0 ? 12 : h12);
        setMinutes(d.getMinutes());
        setAmpm(h24 >= 12 ? "PM" : "AM");
      }
    } else {
      setSelectedDate(null);
    }
  }, [value]);

  const computeCoords = useCallback((): PickerCoords | null => {
    const trigger = triggerRef.current;
    if (!trigger) return null;
    const rect = trigger.getBoundingClientRect();
    const vw = window.innerWidth;
    const vh = window.innerHeight;
    const width = Math.min(350, Math.max(280, vw - 24));
    const left = Math.max(12, Math.min(rect.left, vw - width - 12));
    const spaceBelow = vh - rect.bottom - 12;
    const spaceAbove = rect.top - 12;
    const estHeight = 380;
    const openUp = spaceBelow < estHeight && spaceAbove > spaceBelow;

    if (openUp) {
      const bottom = Math.max(12, Math.min(vh - rect.top + 8, vh - estHeight - 12));
      return { bottom, left, width, openUp: true };
    }
    const top = Math.max(12, Math.min(rect.bottom + 8, vh - estHeight - 12));
    return { top, left, width, openUp: false };
  }, []);

  const openPicker = useCallback(() => {
    if (disabled) return;
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current);
      closeTimerRef.current = null;
    }
    const coords = computeCoords();
    if (coords) {
      setPickerCoords(coords);
    }
    setIsClosing(false);
    setIsRendered(true);
    setIsOpen(true);
  }, [computeCoords, disabled]);

  const closePicker = useCallback(() => {
    if (!isOpen && !isRendered) return;
    setIsOpen(false);
    setIsClosing(true);
    if (closeTimerRef.current !== null) {
      window.clearTimeout(closeTimerRef.current);
    }
    closeTimerRef.current = window.setTimeout(() => {
      setIsRendered(false);
      setIsClosing(false);
      closeTimerRef.current = null;
    }, CLOSE_ANIMATION_MS);
  }, [isOpen, isRendered]);

  const togglePicker = () => {
    if (disabled) return;
    if (isOpen) {
      closePicker();
    } else {
      openPicker();
    }
  };

  useEffect(() => {
    if (!isRendered) return;
    const reposition = (event: Event) => {
      if (event.type === "scroll") {
        const targetEl = event.target as HTMLElement | null;
        if (targetEl && (menuRef.current?.contains(targetEl) || targetEl.closest?.("[data-glass-nested-select='true']"))) {
          return;
        }
      }
      const coords = computeCoords();
      if (coords) {
        setPickerCoords(coords);
      }
    };
    window.addEventListener("resize", reposition);
    window.addEventListener("scroll", reposition, true);
    return () => {
      window.removeEventListener("resize", reposition);
      window.removeEventListener("scroll", reposition, true);
    };
  }, [computeCoords, isRendered]);

  useEffect(() => {
    if (!isOpen) return;
    const handleClickOutside = (event: MouseEvent) => {
      const target = event.target as HTMLElement | null;
      if (!target) return;
      if (
        containerRef.current?.contains(target) ||
        menuRef.current?.contains(target) ||
        target.closest("[data-glass-nested-select='true']")
      ) {
        return;
      }
      closePicker();
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        closePicker();
      }
    };
    document.addEventListener("mousedown", handleClickOutside);
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      document.removeEventListener("mousedown", handleClickOutside);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [closePicker, isOpen]);

  const monthNames = [
    "January", "February", "March", "April", "May", "June",
    "July", "August", "September", "October", "November", "December",
  ];

  const viewYear = currentViewDate.getFullYear();
  const viewMonth = currentViewDate.getMonth();

  const prevMonth = () => {
    setCurrentViewDate(new Date(viewYear, viewMonth - 1, 1));
  };

  const nextMonth = () => {
    setCurrentViewDate(new Date(viewYear, viewMonth + 1, 1));
  };

  const daysInMonth = new Date(viewYear, viewMonth + 1, 0).getDate();
  const firstDayWeekday = new Date(viewYear, viewMonth, 1).getDay();

  const commitDateTime = (newDate: Date | null, newH12 = hours12, newMin = minutes, newAmpm = ampm) => {
    if (!newDate) {
      onChange("");
      return;
    }
    let h24 = newH12 % 12;
    if (newAmpm === "PM") h24 += 12;

    const valStr = toValueString(newDate.getFullYear(), newDate.getMonth(), newDate.getDate(), h24, newMin);
    onChange(valStr);
  };

  const handleDayClick = (dayNum: number) => {
    const d = new Date(viewYear, viewMonth, dayNum);
    setSelectedDate(d);
    commitDateTime(d);
  };

  const handleSetNow = () => {
    const now = new Date();
    setSelectedDate(now);
    setCurrentViewDate(now);
    const h24 = now.getHours();
    const h12 = h24 % 12 === 0 ? 12 : h24 % 12;
    const m = now.getMinutes();
    const period = h24 >= 12 ? "PM" : "AM";
    setHours12(h12);
    setMinutes(m);
    setAmpm(period);
    commitDateTime(now, h12, m, period);
  };

  const handleClear = () => {
    setSelectedDate(null);
    onChange("");
  };

  const displayLabel = useMemo(() => {
    if (!selectedDate) return placeholder;
    return `${selectedDate.toLocaleDateString("en-US", {
      month: "short",
      day: "numeric",
      year: "numeric",
    })}, ${pad(hours12)}:${pad(minutes)} ${ampm}`;
  }, [selectedDate, hours12, minutes, ampm, placeholder]);

  const isToday = (dayNum: number) => {
    const today = new Date();
    return (
      today.getFullYear() === viewYear &&
      today.getMonth() === viewMonth &&
      today.getDate() === dayNum
    );
  };

  const isDaySelected = (dayNum: number) => {
    if (!selectedDate) return false;
    return (
      selectedDate.getFullYear() === viewYear &&
      selectedDate.getMonth() === viewMonth &&
      selectedDate.getDate() === dayNum
    );
  };

  const popoverNode =
    mounted && isRendered && pickerCoords ? (
      <div
        ref={menuRef}
        onMouseDown={(e) => e.stopPropagation()}
        onClick={(e) => e.stopPropagation()}
        style={{
          top: pickerCoords.top,
          bottom: pickerCoords.bottom,
          left: pickerCoords.left,
          width: pickerCoords.width,
        }}
        className={`z-[9990] space-y-3 rounded-[26px] p-4 text-xs liquid-dropdown-menu liquid-dropdown-portal ${
          pickerCoords.openUp ? "liquid-dropdown-menu-up" : ""
        } ${isClosing ? "liquid-dropdown-menu-closing" : ""}`}
      >
        {/* Month & Year Header */}
        <div className="flex items-center justify-between border-b border-white/14 pb-1.5">
          <button
            type="button"
            onClick={prevMonth}
            className="grid h-8 w-8 cursor-pointer place-items-center rounded-full text-slate-300 transition hover:bg-white/15 hover:text-white active:scale-90"
            title="Previous month"
          >
            <ChevronLeft size={16} />
          </button>

          <span className="text-sm font-bold tracking-wide text-white">
            {monthNames[viewMonth]} {viewYear}
          </span>

          <button
            type="button"
            onClick={nextMonth}
            className="grid h-8 w-8 cursor-pointer place-items-center rounded-full text-slate-300 transition hover:bg-white/15 hover:text-white active:scale-90"
            title="Next month"
          >
            <ChevronRight size={16} />
          </button>
        </div>

        {/* Weekday Labels */}
        <div className="grid grid-cols-7 gap-1 text-center text-[10px] font-bold uppercase tracking-wider text-slate-400">
          <span>Su</span>
          <span>Mo</span>
          <span>Tu</span>
          <span>We</span>
          <span>Th</span>
          <span>Fr</span>
          <span>Sa</span>
        </div>

        {/* Days Grid */}
        <div className="grid grid-cols-7 gap-1 text-center">
          {Array.from({ length: firstDayWeekday }).map((_, i) => (
            <div key={`empty-${i}`} className="h-8 w-8" />
          ))}

          {Array.from({ length: daysInMonth }).map((_, i) => {
            const dayNum = i + 1;
            const selected = isDaySelected(dayNum);
            const today = isToday(dayNum);

            return (
              <button
                key={`day-${dayNum}`}
                type="button"
                onClick={() => handleDayClick(dayNum)}
                className={`grid h-8 w-8 cursor-pointer place-items-center rounded-full text-xs font-semibold transition-all duration-150 ${
                  selected
                    ? "liquid-glass-pill-active scale-105 !text-white"
                    : "text-slate-200 hover:liquid-glass-pill-hover hover:text-white"
                } ${today && !selected ? "ring-1 ring-white/40" : ""}`}
              >
                {dayNum}
              </button>
            );
          })}
        </div>

        {/* Time Picker Section */}
        <div className="space-y-2 border-t border-white/14 pt-2.5">
          <div className="flex items-center justify-between font-medium text-slate-300">
            <span className="flex items-center gap-1.5 text-[11px] text-slate-300">
              <Clock size={13} className="text-white" /> Airtime
            </span>

            {/* AM / PM Toggle Pills */}
            <div className="flex items-center rounded-full border border-white/18 bg-white/[0.06] p-0.5 text-[11px]">
              <button
                type="button"
                onClick={() => {
                  setAmpm("AM");
                  commitDateTime(selectedDate ?? new Date(), hours12, minutes, "AM");
                }}
                className={`cursor-pointer rounded-full px-2.5 py-0.5 font-bold transition ${
                  ampm === "AM" ? "liquid-glass-pill-active text-white" : "text-slate-400 hover:text-white"
                }`}
              >
                AM
              </button>
              <button
                type="button"
                onClick={() => {
                  setAmpm("PM");
                  commitDateTime(selectedDate ?? new Date(), hours12, minutes, "PM");
                }}
                className={`cursor-pointer rounded-full px-2.5 py-0.5 font-bold transition ${
                  ampm === "PM" ? "liquid-glass-pill-active text-white" : "text-slate-400 hover:text-white"
                }`}
              >
                PM
              </button>
            </div>
          </div>

          {/* Hours and Minutes Liquid Glass Capsule Dropdowns */}
          <div className="grid grid-cols-2 gap-2">
            <div className="flex items-center gap-1.5">
              <span className="shrink-0 text-[10px] font-bold uppercase text-slate-400">Hour</span>
              <GlassSelect<number>
                value={hours12}
                onChange={(h) => {
                  setHours12(h);
                  commitDateTime(selectedDate ?? new Date(), h, minutes, ampm);
                }}
                options={HOUR_OPTIONS}
                size="sm"
                searchable={false}
                nested
                menuMinWidth={92}
                ariaLabel="Select broadcast hour"
              />
            </div>

            <div className="flex items-center gap-1.5">
              <span className="shrink-0 text-[10px] font-bold uppercase text-slate-400">Min</span>
              <GlassSelect<number>
                value={minutes}
                onChange={(m) => {
                  setMinutes(m);
                  commitDateTime(selectedDate ?? new Date(), hours12, m, ampm);
                }}
                options={MINUTE_OPTIONS}
                size="sm"
                searchable={false}
                nested
                menuMinWidth={92}
                ariaLabel="Select broadcast minute"
              />
            </div>
          </div>
        </div>

        {/* Quick Action Buttons */}
        <div className="flex items-center justify-between gap-2 border-t border-white/10 pt-2">
          <div className="flex items-center gap-1.5">
            <button
              type="button"
              onClick={handleSetNow}
              className="cursor-pointer rounded-full border border-white/15 bg-white/10 px-3 py-1 text-[11px] font-semibold text-slate-200 transition hover:bg-white/20 hover:text-white"
            >
              Now
            </button>
            {selectedDate && (
              <button
                type="button"
                onClick={handleClear}
                className="cursor-pointer rounded-full px-3 py-1 text-[11px] text-slate-400 transition hover:text-rose-300"
              >
                Clear
              </button>
            )}
          </div>

          <button
            type="button"
            onClick={() => {
              if (!selectedDate) {
                const now = new Date();
                setSelectedDate(now);
                commitDateTime(now);
              }
              closePicker();
            }}
            className="liquid-glass-pill-active flex cursor-pointer items-center gap-1.5 rounded-full px-4 py-1 text-xs font-bold text-white"
          >
            <Check size={13} strokeWidth={2.8} /> Done
          </button>
        </div>
      </div>
    ) : null;

  return (
    <div ref={containerRef} className={`relative w-full ${isOpen ? "z-50" : "z-10"} ${className}`}>
      {/* Liquid Frosted Glass Capsule Trigger */}
      <button
        ref={triggerRef}
        type="button"
        disabled={disabled}
        aria-haspopup="dialog"
        aria-expanded={isOpen}
        onClick={togglePicker}
        className={`group relative flex w-full items-center justify-between gap-2.5 rounded-full px-4 py-2.5 text-xs font-medium transition-all duration-300 outline-none liquid-shimmer sm:text-sm ${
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
        <div className="flex min-w-0 items-center gap-2.5 truncate">
          <Calendar size={16} className="shrink-0 text-white" />
          <span className={`truncate ${selectedDate ? "font-semibold text-white" : "text-slate-400"}`}>
            {displayLabel}
          </span>
        </div>

        <div className="flex shrink-0 items-center gap-1.5">
          {selectedDate && !disabled && (
            <span
              onClick={(e) => {
                e.stopPropagation();
                handleClear();
              }}
              className="grid h-5 w-5 cursor-pointer place-items-center rounded-full text-slate-400 transition hover:bg-white/15 hover:text-white"
              title="Clear date"
            >
              <X size={12} />
            </span>
          )}
          <ChevronDown
            size={16}
            className={`transition-transform duration-[350ms] ease-[cubic-bezier(0.34,1.56,0.64,1)] ${
              isOpen ? "scale-110 rotate-180 text-white" : "text-slate-400 group-hover:text-slate-200"
            }`}
          />
        </div>
      </button>

      {popoverNode && createPortal(popoverNode, document.body)}
    </div>
  );
}
