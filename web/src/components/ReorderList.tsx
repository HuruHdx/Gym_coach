import { useState, type ReactNode } from "react";
import {
  DndContext,
  DragOverlay,
  KeyboardSensor,
  PointerSensor,
  closestCenter,
  useSensor,
  useSensors,
  type DragEndEvent,
} from "@dnd-kit/core";
import { restrictToVerticalAxis } from "@dnd-kit/modifiers";
import {
  SortableContext,
  arrayMove,
  sortableKeyboardCoordinates,
  useSortable,
  verticalListSortingStrategy,
} from "@dnd-kit/sortable";
import { CSS } from "@dnd-kit/utilities";
import { GripVertical } from "lucide-react";

type ListProps = {
  ids: string[];
  labelOf: (id: string) => string;
  onReorder: (ids: string[]) => void;
  className?: string;
  children: ReactNode;
};

export function ReorderList({ ids, labelOf, onReorder, className, children }: ListProps) {
  const [activeId, setActiveId] = useState<string | null>(null);
  const sensors = useSensors(
    useSensor(PointerSensor, { activationConstraint: { distance: 6 } }),
    useSensor(KeyboardSensor, { coordinateGetter: sortableKeyboardCoordinates }),
  );

  function onDragEnd(event: DragEndEvent) {
    setActiveId(null);
    const { active, over } = event;
    if (!over || active.id === over.id) return;
    const oldIndex = ids.indexOf(String(active.id));
    const newIndex = ids.indexOf(String(over.id));
    if (oldIndex < 0 || newIndex < 0) return;
    onReorder(arrayMove(ids, oldIndex, newIndex));
  }

  return (
    <DndContext
      sensors={sensors}
      collisionDetection={closestCenter}
      modifiers={[restrictToVerticalAxis]}
      onDragStart={(event) => setActiveId(String(event.active.id))}
      onDragCancel={() => setActiveId(null)}
      onDragEnd={onDragEnd}
    >
      <SortableContext items={ids} strategy={verticalListSortingStrategy}>
        <ul className={className}>{children}</ul>
      </SortableContext>
      <DragOverlay>
        {activeId ? (
          <div className="smoked-glass-float flex items-center gap-2 rounded-xl px-3 py-2.5">
            <GripVertical size={15} strokeWidth={1.75} className="text-[var(--text-secondary)]" aria-hidden />
            <span className="font-display text-sm font-bold">{labelOf(activeId)}</span>
          </div>
        ) : null}
      </DragOverlay>
    </DndContext>
  );
}

type ItemProps = {
  id: string;
  className?: string;
  handleClassName?: string;
  handleSide?: "left" | "right";
  children: ReactNode;
};

export function ReorderItem({
  id,
  className,
  handleClassName,
  handleSide = "left",
  children,
}: ItemProps) {
  const { attributes, listeners, setNodeRef, transform, transition, isDragging } = useSortable({ id });
  const handle = (
    <button
      type="button"
      aria-label="拖动调整顺序"
      className={`${handleClassName ?? "mt-0.5"} grid h-8 w-6 shrink-0 cursor-grab touch-none place-items-center rounded-md text-[var(--text-secondary)] active:cursor-grabbing`}
      {...attributes}
      {...listeners}
    >
      <GripVertical size={15} strokeWidth={1.75} aria-hidden />
    </button>
  );
  return (
    <li
      ref={setNodeRef}
      style={{
        transform: CSS.Transform.toString(transform),
        transition,
      }}
      className={`flex gap-1.5 ${handleSide === "right" ? "items-center" : "items-start"} ${
        isDragging ? "relative z-10 opacity-35" : ""
      } ${className ?? ""}`}
    >
      {handleSide === "left" ? handle : null}
      <div className="min-w-0 flex-1">{children}</div>
      {handleSide === "right" ? handle : null}
    </li>
  );
}
