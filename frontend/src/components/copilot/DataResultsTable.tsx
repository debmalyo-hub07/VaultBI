"use client";

import { useMemo, useState } from "react";
import {
  flexRender,
  getCoreRowModel,
  getFilteredRowModel,
  getPaginationRowModel,
  getSortedRowModel,
  useReactTable,
  type ColumnDef,
  type SortingFn,
  type SortingState,
} from "@tanstack/react-table";
import { ArrowUpDown, Search } from "lucide-react";

interface DataResultsTableProps {
  columns: string[];
  rows: Array<Record<string, unknown>>;
  columnSorting?: Record<string, SortingFn<Record<string, unknown>>>;
  showSearch?: boolean;
}

export function DataResultsTable({ columns, rows, columnSorting, showSearch = true }: DataResultsTableProps) {
  const [sorting, setSorting] = useState<SortingState>([]);
  const [globalFilter, setGlobalFilter] = useState("");
  const numericColumns = useMemo(() => new Set(columns.filter((column) => {
    const example = rows.find((row) => row[column] !== null && row[column] !== undefined)?.[column];
    return typeof example === "number" || (
      typeof example === "string" && /^-?[\d,.]+(?:\s[A-Z]{3})?$/.test(example)
    );
  })), [columns, rows]);

  const tableColumns = useMemo<Array<ColumnDef<Record<string, unknown>>>>(
    () =>
      columns.map((colKey) => ({
        accessorKey: colKey,
        sortingFn: columnSorting?.[colKey] ?? "auto",
        header: () => colKey.replaceAll("_", " "),
        cell: (info) => {
          const val = info.getValue();
          if (val === null || val === undefined) return "—";
          return String(val);
        },
      })),
    [columns, columnSorting],
  );

  const table = useReactTable({
    data: rows,
    columns: tableColumns,
    state: { sorting, globalFilter: showSearch ? globalFilter : "" },
    onSortingChange: setSorting,
    onGlobalFilterChange: setGlobalFilter,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getFilteredRowModel: getFilteredRowModel(),
    getPaginationRowModel: getPaginationRowModel(),
    initialState: { pagination: { pageSize: 8 } },
  });

  if (!columns.length || !rows.length) {
    return (
      <div className="rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-4 text-xs text-[var(--text-muted)]">
        No rows returned for this filter window.
      </div>
    );
  }

  return (
    <div className="space-y-3 rounded-xl border border-[var(--border-subtle)] bg-[var(--bg-surface)] p-3 sm:p-4">
      <div className="flex flex-wrap items-center justify-between gap-2">
        {showSearch && <div className="relative min-w-0 max-w-xs flex-1">
          <Search className="pointer-events-none absolute left-3 top-2.5 h-3.5 w-3.5 text-[var(--text-muted)]" />
          <input
            type="text"
            value={globalFilter}
            onChange={(e) => {
              table.setPageIndex(0);
              setGlobalFilter(e.target.value);
            }}
            placeholder="Filter rows..."
            aria-label="Filter result rows"
            className="w-full rounded-lg border border-[var(--border-subtle)] bg-[var(--bg-card)] py-1.5 pl-8 pr-3 text-xs outline-none focus:border-[var(--accent-primary)]"
          />
        </div>}
        <span className="font-mono text-xs text-[var(--text-muted)] tabular-nums">
          {table.getFilteredRowModel().rows.length} row(s)
        </span>
      </div>

      <div className="overflow-x-auto">
        <table className="w-full text-left text-xs">
          <thead className="border-b border-[var(--border-subtle)] text-[var(--text-muted)]">
            {table.getHeaderGroups().map((hg) => (
              <tr key={hg.id}>
                {hg.headers.map((header) => (
                  <th key={header.id} scope="col"
                    aria-sort={header.column.getIsSorted() === "asc" ? "ascending" : header.column.getIsSorted() === "desc" ? "descending" : undefined}
                    className={`whitespace-nowrap py-2 pr-4 text-xs font-semibold ${numericColumns.has(header.column.id) ? "text-right" : ""}`}>
                    <button
                      type="button"
                      onClick={header.column.getToggleSortingHandler()}
                      className="inline-flex items-center gap-1 hover:text-[var(--text-primary)] cursor-pointer"
                    >
                      {flexRender(header.column.columnDef.header, header.getContext())}
                      <ArrowUpDown className="h-3 w-3 opacity-60" />
                    </button>
                  </th>
                ))}
              </tr>
            ))}
          </thead>
          <tbody className="divide-y divide-[var(--border-subtle)] font-mono">
            {table.getFilteredRowModel().rows.length === 0 && (
              <tr><td colSpan={columns.length} className="py-3 text-center text-[var(--text-muted)]">
                No matching rows. Clear the filter to see all results.
              </td></tr>
            )}
            {table.getRowModel().rows.map((row) => (
              <tr key={row.id} className="transition hover:bg-[var(--bg-elevated)]">
                {row.getVisibleCells().map((cell) => (
                  <td key={cell.id} className={`whitespace-nowrap py-2 pr-4 tabular-nums text-[var(--text-secondary)] ${
                    numericColumns.has(cell.column.id) ? "text-right" : ""
                  }`}>
                    {flexRender(cell.column.columnDef.cell, cell.getContext())}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {table.getPageCount() > 1 && (
        <div className="flex items-center justify-between pt-1 text-xs text-[var(--text-muted)]">
          <span className="font-mono tabular-nums">
            Page {table.getState().pagination.pageIndex + 1} of {table.getPageCount()}
          </span>
          <div className="flex gap-2">
            <button
              type="button"
              onClick={() => table.previousPage()}
              disabled={!table.getCanPreviousPage()}
              className="rounded-md border border-[var(--border-subtle)] px-2.5 py-1 disabled:opacity-40 cursor-pointer"
            >
              Prev
            </button>
            <button
              type="button"
              onClick={() => table.nextPage()}
              disabled={!table.getCanNextPage()}
              className="rounded-md border border-[var(--border-subtle)] px-2.5 py-1 disabled:opacity-40 cursor-pointer"
            >
              Next
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
