"use client";

import React, { useState, useEffect, useMemo, useCallback, useRef } from "react";
import { createPortal } from "react-dom";
import { useApp } from "@/context/AppContext";
import { useHierarchy, notifyMasterDataUpdated } from "@/hooks/useHierarchy";
import { API_BASE } from "@/lib/api";
import {
  Building2,
  FolderTree,
  Folder,
  FileText,
  Plus,
  Pencil,
  Search,
  X,
  AlertTriangle,
  Lock,
  Users,
  Trash2,
  Power,
  ChevronDown,
  ChevronRight,
  ChevronLeft,
  Check,
  ShieldCheck,
} from "lucide-react";

const TABS = [
  { key: "departments", label: "Departments", icon: Building2 },
  { key: "categories", label: "Categories", icon: FolderTree },
  { key: "subcategories", label: "Subcategories", icon: Folder },
  { key: "items", label: "Items", icon: FileText },
];

const PAGE_SIZE_OPTIONS = [5, 10, 20, 50];
const MASTER_DATA_DRAFTS_KEY = "tms_master_data_form_drafts_v1";

function loadFormDrafts() {
  if (typeof window === "undefined") return {};
  try {
    const raw = window.sessionStorage.getItem(MASTER_DATA_DRAFTS_KEY);
    const parsed = raw ? JSON.parse(raw) : {};
    return parsed && typeof parsed === "object" ? parsed : {};
  } catch {
    return {};
  }
}

function saveFormDrafts(drafts) {
  if (typeof window === "undefined") return;
  try {
    window.sessionStorage.setItem(MASTER_DATA_DRAFTS_KEY, JSON.stringify(drafts));
  } catch {
    // Ignore storage quota or restricted-mode errors
  }
}

function getMasterModalDraftKey(type, record) {
  if (!record) return `${type}:add`;
  const id =
    type === "department"
      ? record.department_id
      : type === "category"
      ? record.category_id
      : type === "subcategory"
      ? record.sub_category_id
      : record.item_id;
  return `${type}:edit:${id}`;
}

function getEmployeeModalDraftKey(employee) {
  const id = employee?.employee_id ?? employee?.id;
  return `employee:edit:${id}`;
}

function getInitials(name = "") {
  return (
    name
      .split(/\s+/)
      .filter((w) => w && w !== "&")
      .slice(0, 2)
      .map((w) => w[0])
      .join("")
      .toUpperCase() || "D"
  );
}

function MultiSelectDropdown({ label, placeholder, options, selectedValues, onToggle, error }) {
  const [open, setOpen] = useState(false);
  const [menuStyle, setMenuStyle] = useState(null);
  const triggerRef = useRef(null);
  const menuRef = useRef(null);

  const updatePosition = useCallback(() => {
    if (!triggerRef.current) return;
    const rect = triggerRef.current.getBoundingClientRect();
    const spaceBelow = window.innerHeight - rect.bottom;
    const spaceAbove = rect.top;
    const maxMenuHeight = 220;
    const openUpwards = spaceBelow < maxMenuHeight + 12 && spaceAbove > spaceBelow;

    if (openUpwards) {
      setMenuStyle({
        position: "fixed",
        left: rect.left,
        width: rect.width,
        bottom: window.innerHeight - rect.top + 6,
        maxHeight: Math.min(maxMenuHeight, Math.max(120, spaceAbove - 16)),
        zIndex: 9999,
      });
    } else {
      setMenuStyle({
        position: "fixed",
        left: rect.left,
        width: rect.width,
        top: rect.bottom + 6,
        maxHeight: Math.min(maxMenuHeight, Math.max(120, spaceBelow - 16)),
        zIndex: 9999,
      });
    }
  }, []);

  useEffect(() => {
    if (!open) return;
    updatePosition();
    const handleOutside = (e) => {
      if (
        triggerRef.current &&
        !triggerRef.current.contains(e.target) &&
        menuRef.current &&
        !menuRef.current.contains(e.target)
      ) {
        setOpen(false);
      }
    };
    const handleReposition = () => updatePosition();
    document.addEventListener("mousedown", handleOutside);
    window.addEventListener("resize", handleReposition);
    window.addEventListener("scroll", handleReposition, true);
    return () => {
      document.removeEventListener("mousedown", handleOutside);
      window.removeEventListener("resize", handleReposition);
      window.removeEventListener("scroll", handleReposition, true);
    };
  }, [open, updatePosition]);

  const selectedLabels = options
    .filter((o) => selectedValues.includes(o.value))
    .map((o) => o.label);

  const buttonText =
    selectedLabels.length === 0
      ? placeholder
      : selectedLabels.length <= 2
      ? selectedLabels.join(", ")
      : `${selectedLabels.slice(0, 2).join(", ")} +${selectedLabels.length - 2} more`;

  return (
    <div className="relative">
      <label className="block text-xs font-bold uppercase tracking-wider text-slate-500 mb-1.5">
        {label}
      </label>

      <button
        ref={triggerRef}
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        className={`w-full flex items-center justify-between gap-2 px-3.5 py-2.5 rounded-xl border text-sm bg-white text-slate-900 cursor-pointer transition-all ${
          error
            ? "border-red-400 focus:ring-2 focus:ring-red-200"
            : "border-slate-200 hover:border-indigo-300 focus:border-indigo-500"
        }`}
      >
        <span
          className={`truncate ${
            selectedLabels.length ? "text-slate-900 font-medium" : "text-slate-400"
          }`}
        >
          {buttonText}
        </span>
        <ChevronDown
          className={`w-4 h-4 text-slate-400 shrink-0 transition-transform ${
            open ? "rotate-180" : ""
          }`}
        />
      </button>

      {open &&
        menuStyle &&
        typeof document !== "undefined" &&
        createPortal(
          <div
            ref={menuRef}
            style={menuStyle}
            className="overflow-y-auto rounded-xl border border-slate-200 bg-white shadow-2xl p-1.5 space-y-0.5"
          >
            {options.length === 0 ? (
              <div className="px-3 py-2 text-xs text-slate-400">No options available.</div>
            ) : (
              options.map((opt) => {
                const checked = selectedValues.includes(opt.value);
                return (
                  <button
                    key={opt.value}
                    type="button"
                    onClick={() => onToggle(opt.value)}
                    className={`w-full flex items-center justify-between px-3 py-2 rounded-lg text-left text-sm cursor-pointer transition-colors ${
                      checked
                        ? "bg-indigo-50 text-indigo-800 font-semibold"
                        : "text-slate-700 hover:bg-slate-50"
                    }`}
                  >
                    <span className="truncate">{opt.label}</span>
                    {checked && <Check className="w-4 h-4 text-indigo-600 shrink-0" />}
                  </button>
                );
              })
            )}
          </div>,
          document.body
        )}

      {error && (
        <p className="mt-1.5 text-xs font-medium text-red-600">
          {error}
        </p>
      )}
    </div>
  );
}

function PaginationBar({ page, totalPages, totalItems, pageSize, onPageSizeChange, onPageChange }) {
  if (totalItems === 0) return null;
  const start = (page - 1) * pageSize + 1;
  const end = Math.min(page * pageSize, totalItems);
  return (
    <div className="px-5 py-3 border-t border-slate-100 flex flex-wrap items-center justify-between gap-3 text-xs text-slate-500 bg-slate-50/40">
      <div className="flex items-center gap-3 flex-wrap">
        <label className="inline-flex items-center gap-1.5 text-slate-600 font-medium">
          <span>Rows per page</span>
          <select
            value={pageSize}
            onChange={(e) => onPageSizeChange(Number(e.target.value))}
            className="cursor-pointer px-2 py-1 text-xs font-semibold rounded-lg border border-slate-200 bg-white text-slate-700 focus:outline-none focus:border-indigo-500"
          >
            {PAGE_SIZE_OPTIONS.map((opt) => (
              <option key={opt} value={opt}>
                {opt}
              </option>
            ))}
          </select>
        </label>
        <span>
          Showing <b className="text-slate-700">{start}–{end}</b> of{" "}
          <b className="text-slate-700">{totalItems}</b>
        </span>
      </div>
      <div className="flex items-center gap-1.5">
        <button
          type="button"
          disabled={page <= 1}
          onClick={() => onPageChange(page - 1)}
          className="cursor-pointer disabled:cursor-not-allowed inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-200 bg-white text-slate-700 font-semibold hover:bg-slate-50 disabled:opacity-40"
        >
          <ChevronLeft className="w-3.5 h-3.5" />
          Prev
        </button>
        <span className="px-2 font-semibold text-slate-700">
          {page} / {totalPages}
        </span>
        <button
          type="button"
          disabled={page >= totalPages}
          onClick={() => onPageChange(page + 1)}
          className="cursor-pointer disabled:cursor-not-allowed inline-flex items-center gap-1 px-2.5 py-1.5 rounded-lg border border-slate-200 bg-white text-slate-700 font-semibold hover:bg-slate-50 disabled:opacity-40"
        >
          Next
          <ChevronRight className="w-3.5 h-3.5" />
        </button>
      </div>
    </div>
  );
}

export default function MasterDataView() {
  const {
    showToast,
    refreshDepartments,
    refreshEmployees,
    users: appUsers = [],
    employees: legacyEmployees = [],
  } = useApp();
  const appEmployees = appUsers.length > 0 ? appUsers : legacyEmployees;
  const {
    categories,
    subCategories,
    items,
    loading: hierarchyLoading,
    refreshHierarchy,
  } = useHierarchy({ includeInactive: true });

  const [activeTab, setActiveTab] = useState("departments");
  const [searchQuery, setSearchQuery] = useState("");
  const [statusFilter, setStatusFilter] = useState("active"); // "active" | "inactive" | "all"
  const [deptFilter, setDeptFilter] = useState(""); // Categories table filter
  const [catFilter, setCatFilter] = useState(""); // Subcategories & Items table filter
  const [subFilter, setSubFilter] = useState(""); // Items table filter
  const [page, setPage] = useState(1);
  const [pageSize, setPageSize] = useState(10);

  // Departments state
  const [departments, setDepartments] = useState([]);
  const [deptLoading, setDeptLoading] = useState(true);

  // Expanded Department Row (click row to view mapped categories + employees)
  const [expandedDeptId, setExpandedDeptId] = useState(null);
  const [expandedDeptEmployees, setExpandedDeptEmployees] = useState([]);
  const [expandedDeptLoading, setExpandedDeptLoading] = useState(false);

  // Unified Add/Edit Modal State
  const [modal, setModal] = useState(null);
  const [formName, setFormName] = useState("");
  const [formSelectedIds, setFormSelectedIds] = useState([]);
  const [formParentCatId, setFormParentCatId] = useState("");
  const [formParentSubId, setFormParentSubId] = useState("");
  const [formError, setFormError] = useState("");
  const [formMappingError, setFormMappingError] = useState("");
  const [apiError, setApiError] = useState("");
  const [saving, setSaving] = useState(false);

  // Department Modal Employees
  const [modalDeptEmployees, setModalDeptEmployees] = useState([]);
  const [modalDeptEmpsLoading, setModalDeptEmpsLoading] = useState(false);

  // Update Employee Modal (manager-aware)
  const [empModal, setEmpModal] = useState(null); // { employee, sourceDeptId }
  const [empNewDept, setEmpNewDept] = useState("");
  const [empNewManagerId, setEmpNewManagerId] = useState("");
  const [empModalError, setEmpModalError] = useState("");
  const [empSaving, setEmpSaving] = useState(false);

  // Persisted form drafts (synced with sessionStorage)
  const [formDrafts, setFormDrafts] = useState(() => loadFormDrafts());

  const saveDraft = useCallback((key, value) => {
    if (!key) return;
    setFormDrafts((prev) => {
      const next = { ...prev, [key]: value };
      saveFormDrafts(next);
      return next;
    });
  }, []);

  const clearDraft = useCallback((key) => {
    if (!key) return;
    setFormDrafts((prev) => {
      if (!(key in prev)) return prev;
      const next = { ...prev };
      delete next[key];
      saveFormDrafts(next);
      return next;
    });
  }, []);

  // Auto-persist active Master Data modal draft on every change
  useEffect(() => {
    if (!modal) return;
    const key = getMasterModalDraftKey(modal.type, modal.record);
    saveDraft(key, {
      formName,
      formSelectedIds,
      formParentCatId,
      formParentSubId,
    });
  }, [modal, formName, formSelectedIds, formParentCatId, formParentSubId, saveDraft]);

  // Auto-persist active Update Employee modal draft on every change
  useEffect(() => {
    if (!empModal?.employee) return;
    const key = getEmployeeModalDraftKey(empModal.employee);
    saveDraft(key, {
      empNewDept,
      empNewManagerId,
    });
  }, [empModal, empNewDept, empNewManagerId, saveDraft]);

  const fetchDepartments = useCallback(async () => {
    try {
      setDeptLoading(true);
      const res = await fetch(`${API_BASE}/departments?include_inactive=true`, {
        credentials: "include",
        headers: { "Content-Type": "application/json" },
      });
      if (res.ok) {
        const json = await res.json();
        setDepartments(Array.isArray(json?.data) ? json.data : []);
      }
    } catch (err) {
      console.error("Failed to load departments:", err);
    } finally {
      setDeptLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchDepartments();
  }, [fetchDepartments]);

  const fetchDeptEmployees = useCallback(async (deptId) => {
    const res = await fetch(`${API_BASE}/departments/${deptId}/employees`, {
      credentials: "include",
      headers: { "Content-Type": "application/json" },
    });
    if (!res.ok) return [];
    const json = await res.json();
    return Array.isArray(json?.data) ? json.data : [];
  }, []);

  // Reset pagination when tab, filters, or page size change
  useEffect(() => {
    setPage(1);
  }, [activeTab, searchQuery, statusFilter, deptFilter, catFilter, subFilter, pageSize]);

  const syncAllData = async () => {
    await Promise.all([
      fetchDepartments(),
      refreshHierarchy(),
      typeof refreshDepartments === "function" ? refreshDepartments() : Promise.resolve(),
      typeof refreshEmployees === "function" ? refreshEmployees() : Promise.resolve(),
    ]);
    notifyMasterDataUpdated();

    if (expandedDeptId) {
      const emps = await fetchDeptEmployees(expandedDeptId);
      setExpandedDeptEmployees(emps);
    }
    if (modal?.type === "department" && modal?.record?.department_id) {
      const emps = await fetchDeptEmployees(modal.record.department_id);
      setModalDeptEmployees(emps);
      setModal((prev) =>
        prev && prev.record
          ? { ...prev, record: { ...prev.record, employee_count: emps.length } }
          : prev
      );
    }
  };

  // --- Expand Department Row ---
  const handleToggleDeptRow = async (dept) => {
    if (expandedDeptId === dept.department_id) {
      setExpandedDeptId(null);
      setExpandedDeptEmployees([]);
      return;
    }
    setExpandedDeptId(dept.department_id);
    setExpandedDeptLoading(true);
    try {
      const emps = await fetchDeptEmployees(dept.department_id);
      setExpandedDeptEmployees(emps);
    } finally {
      setExpandedDeptLoading(false);
    }
  };

  // --- Open / Close Update Employee Modal ---
  const openUpdateEmployeeModal = (emp, sourceDeptId) => {
    const draftKey = getEmployeeModalDraftKey(emp);
    const draft = formDrafts[draftKey];
    setEmpModal({ employee: emp, sourceDeptId });
    setEmpNewDept(draft?.empNewDept !== undefined ? draft.empNewDept : emp.department || "");
    setEmpNewManagerId(
      draft?.empNewManagerId !== undefined
        ? draft.empNewManagerId
        : emp.manager_id
        ? String(emp.manager_id)
        : ""
    );
    setEmpModalError("");
  };

  const closeEmpModal = ({ discardDraft = false } = {}) => {
    if (discardDraft && empModal?.employee) {
      clearDraft(getEmployeeModalDraftKey(empModal.employee));
    }
    setEmpModal(null);
    setEmpModalError("");
  };

  // Active managers (Approver) in the selected target department
  const managersInSelectedDept = useMemo(() => {
    if (!empNewDept) return [];
    const target = empNewDept.trim().toLowerCase();
    return (appEmployees || []).filter((e) => {
      const dept = (e.department || e.dept || "").trim().toLowerCase();
      const isActive = e.active !== false && e.status !== "Inactive";
      const empId = Number(e.employee_id ?? e.id);
      return (
        isActive &&
        e.role === "Approver" &&
        dept === target &&
        empId !== Number(empModal?.employee?.employee_id)
      );
    });
  }, [appEmployees, empNewDept, empModal]);

  const handleSaveEmployeeDept = async (e) => {
    e.preventDefault();
    if (!empModal?.employee) return;
    setEmpModalError("");

    const emp = empModal.employee;
    if (!empNewDept) {
      setEmpModalError("Please select a department.");
      return;
    }

    const isDeptChanging =
      (emp.department || "").trim().toLowerCase() !== empNewDept.trim().toLowerCase();

    if (isDeptChanging && emp.role === "Approver" && (emp.direct_report_count ?? 0) > 0) {
      setEmpModalError(
        `Cannot move manager "${emp.name}": ${emp.direct_report_count} active employee(s) still report to them. Reassign those employees first.`
      );
      return;
    }

    if (emp.role === "Employee") {
      if (managersInSelectedDept.length === 0) {
        setEmpModalError(
          `No active manager (Approver) exists in "${empNewDept}". Move or add a manager to "${empNewDept}" first.`
        );
        return;
      }
      if (!empNewManagerId) {
        setEmpModalError(`Please select a manager from "${empNewDept}".`);
        return;
      }
    }

    setEmpSaving(true);
    try {
      const res = await fetch(
        `${API_BASE}/departments/${empModal.sourceDeptId}/reassign-employee`,
        {
          method: "PUT",
          credentials: "include",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({
            employee_id: emp.employee_id,
            new_department: empNewDept,
            new_manager_id: emp.role === "Employee" ? Number(empNewManagerId) : null,
          }),
        }
      );
      const json = await res.json();
      if (!res.ok) throw new Error(json.message || "Failed to update employee.");

      showToast(`Updated ${emp.name} → "${empNewDept}".`);
      closeEmpModal({ discardDraft: true });
      await syncAllData();
    } catch (err) {
      setEmpModalError(err.message || "Failed to update employee.");
    } finally {
      setEmpSaving(false);
    }
  };

  // --- Open Master Data Modals ---
  const closeModal = ({ discardDraft = false } = {}) => {
    if (discardDraft && modal) {
      clearDraft(getMasterModalDraftKey(modal.type, modal.record));
    }
    setModal(null);
    setFormName("");
    setFormSelectedIds([]);
    setFormParentCatId("");
    setFormParentSubId("");
    setFormError("");
    setFormMappingError("");
    setApiError("");
    setModalDeptEmployees([]);
  };

  const openDeptModal = async (dept = null) => {
    const draftKey = getMasterModalDraftKey("department", dept);
    const draft = formDrafts[draftKey];
    const defaultSelected =
      dept && Array.isArray(dept.mapped_categories)
        ? dept.mapped_categories.map((c) => Number(c.category_id))
        : [];
    setFormName(draft?.formName !== undefined ? draft.formName : dept ? dept.name : "");
    setFormSelectedIds(
      Array.isArray(draft?.formSelectedIds) ? draft.formSelectedIds : defaultSelected
    );
    setFormError("");
    setFormMappingError("");
    setApiError("");
    setModalDeptEmployees([]);
    setModal({ type: "department", mode: dept ? "edit" : "add", record: dept });

    if (dept) {
      setModalDeptEmpsLoading(true);
      try {
        const emps = await fetchDeptEmployees(dept.department_id);
        setModalDeptEmployees(emps);
      } finally {
        setModalDeptEmpsLoading(false);
      }
    }
  };

  const openCatModal = (cat = null) => {
    const draftKey = getMasterModalDraftKey("category", cat);
    const draft = formDrafts[draftKey];
    const defaultSelected = cat && Array.isArray(cat.departments) ? [...cat.departments] : [];
    setFormName(draft?.formName !== undefined ? draft.formName : cat ? cat.name : "");
    setFormSelectedIds(
      Array.isArray(draft?.formSelectedIds) ? draft.formSelectedIds : defaultSelected
    );
    setFormError("");
    setFormMappingError("");
    setApiError("");
    setModal({ type: "category", mode: cat ? "edit" : "add", record: cat });
  };

  const openSubModal = (sub = null) => {
    const draftKey = getMasterModalDraftKey("subcategory", sub);
    const draft = formDrafts[draftKey];
    const defaultCat = sub
      ? String(sub.category_id)
      : catFilter || String((categories.find((c) => c.active) || categories[0])?.category_id || "");
    setFormName(draft?.formName !== undefined ? draft.formName : sub ? sub.name : "");
    setFormParentCatId(draft?.formParentCatId !== undefined ? draft.formParentCatId : defaultCat);
    setFormError("");
    setApiError("");
    setModal({ type: "subcategory", mode: sub ? "edit" : "add", record: sub });
  };

  const openItemModal = (item = null) => {
    const draftKey = getMasterModalDraftKey("item", item);
    const draft = formDrafts[draftKey];
    const defaultCat = item
      ? String(item.category_id)
      : catFilter || String((categories.find((c) => c.active) || categories[0])?.category_id || "");
    const resolvedCat = draft?.formParentCatId !== undefined ? draft.formParentCatId : defaultCat;
    setFormParentCatId(resolvedCat);
    const subsInCat = subCategories.filter((s) => String(s.category_id) === resolvedCat);
    const defaultSub = item
      ? String(item.sub_category_id)
      : subFilter || String((subsInCat.find((s) => s.active) || subsInCat[0])?.sub_category_id || "");
    const resolvedSub = draft?.formParentSubId !== undefined ? draft.formParentSubId : defaultSub;
    setFormName(draft?.formName !== undefined ? draft.formName : item ? item.name : "");
    setFormParentSubId(resolvedSub);
    setFormError("");
    setApiError("");
    setModal({ type: "item", mode: item ? "edit" : "add", record: item });
  };

  // --- Guards & Single-Child Checks ---
  const soleCategoriesForDept = useMemo(() => {
    if (!modal || modal.type !== "department" || !modal.record) return [];
    const deptName = modal.record.name.trim().toLowerCase();
    return categories.filter((c) => {
      if (c.name.trim().toLowerCase() === "others") return false;
      const depts = Array.isArray(c.departments) ? c.departments : [];
      return depts.length === 1 && depts[0].trim().toLowerCase() === deptName;
    });
  }, [modal, categories]);

  const isOnlyActiveSubInParent = useMemo(() => {
    if (!modal || modal.type !== "subcategory" || !modal.record || !modal.record.active) return false;
    const activeSiblings = subCategories.filter(
      (s) => Number(s.category_id) === Number(modal.record.category_id) && s.active
    );
    return activeSiblings.length <= 1;
  }, [modal, subCategories]);

  const isOnlyActiveItemInParent = useMemo(() => {
    if (!modal || modal.type !== "item" || !modal.record || !modal.record.active) return false;
    const activeSiblings = items.filter(
      (i) => Number(i.sub_category_id) === Number(modal.record.sub_category_id) && i.active
    );
    return activeSiblings.length <= 1;
  }, [modal, items]);

  // --- Save / Toggle / Delete ---
  const handleSaveModal = async (e) => {
    e.preventDefault();
    if (!modal) return;
    setFormError("");
    setFormMappingError("");
    setApiError("");

    const trimmed = formName.trim();
    if (!trimmed) {
      setFormError("Name is required.");
      return;
    }
    if (trimmed.length < 2) {
      setFormError("Name must be at least 2 characters.");
      return;
    }

    if (modal.type === "category") {
      const isOthers = modal.record?.name?.trim().toLowerCase() === "others";
      if (!isOthers && formSelectedIds.length === 0) {
        setFormMappingError("Select at least one support department.");
        return;
      }
    }
    if (modal.type === "subcategory" && !formParentCatId) {
      setApiError("Please select a parent category.");
      return;
    }
    if (modal.type === "item" && !formParentSubId) {
      setApiError("Please select a parent subcategory.");
      return;
    }

    setSaving(true);
    try {
      let url = "";
      let method = modal.mode === "edit" ? "PUT" : "POST";
      let body = {};

      if (modal.type === "department") {
        url =
          modal.mode === "edit"
            ? `${API_BASE}/departments/${modal.record.department_id}`
            : `${API_BASE}/departments`;
        body = { name: trimmed, category_ids: formSelectedIds };
      } else if (modal.type === "category") {
        url =
          modal.mode === "edit"
            ? `${API_BASE}/categories/${modal.record.category_id}`
            : `${API_BASE}/categories`;
        body = { name: trimmed, departments: formSelectedIds };
      } else if (modal.type === "subcategory") {
        url =
          modal.mode === "edit"
            ? `${API_BASE}/subcategories/${modal.record.sub_category_id}`
            : `${API_BASE}/subcategories`;
        body = { name: trimmed, category_id: Number(formParentCatId) };
      } else if (modal.type === "item") {
        url =
          modal.mode === "edit"
            ? `${API_BASE}/items/${modal.record.item_id}`
            : `${API_BASE}/items`;
        body = { name: trimmed, sub_category_id: Number(formParentSubId) };
      }

      const res = await fetch(url, {
        method,
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.message || "Operation failed.");

      showToast(
        modal.mode === "edit"
          ? `Updated "${trimmed}" successfully.`
          : `Created "${trimmed}" successfully.`
      );
      await syncAllData();
      closeModal({ discardDraft: true });
    } catch (err) {
      setApiError(err.message || "Failed to save changes.");
    } finally {
      setSaving(false);
    }
  };

  const handleToggleActive = async () => {
    if (!modal?.record) return;
    setSaving(true);
    setApiError("");
    const nextActive = !modal.record.active;
    try {
      let url = "";
      if (modal.type === "department") url = `${API_BASE}/departments/${modal.record.department_id}`;
      else if (modal.type === "category") url = `${API_BASE}/categories/${modal.record.category_id}`;
      else if (modal.type === "subcategory") url = `${API_BASE}/subcategories/${modal.record.sub_category_id}`;
      else if (modal.type === "item") url = `${API_BASE}/items/${modal.record.item_id}`;

      const res = await fetch(url, {
        method: "PUT",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ active: nextActive }),
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.message || "Failed to update status.");

      showToast(`"${modal.record.name}" ${nextActive ? "reactivated" : "deactivated"} successfully.`);
      await syncAllData();
      closeModal({ discardDraft: true });
    } catch (err) {
      setApiError(err.message || "Failed to update status.");
    } finally {
      setSaving(false);
    }
  };

  const handleDelete = async () => {
    if (!modal?.record) return;
    setSaving(true);
    setApiError("");
    try {
      let url = "";
      if (modal.type === "department") url = `${API_BASE}/departments/${modal.record.department_id}`;
      else if (modal.type === "category") url = `${API_BASE}/categories/${modal.record.category_id}`;
      else if (modal.type === "subcategory") url = `${API_BASE}/subcategories/${modal.record.sub_category_id}`;
      else if (modal.type === "item") url = `${API_BASE}/items/${modal.record.item_id}`;

      const res = await fetch(url, {
        method: "DELETE",
        credentials: "include",
        headers: { "Content-Type": "application/json" },
      });
      const json = await res.json();
      if (!res.ok) throw new Error(json.message || "Failed to delete.");

      showToast(`"${modal.record.name}" deleted successfully.`);
      await syncAllData();
      closeModal({ discardDraft: true });
    } catch (err) {
      setApiError(err.message || "Failed to delete.");
    } finally {
      setSaving(false);
    }
  };

  // --- Filtered & Paginated Data ---
  const matchStatus = (isActive) => {
    if (statusFilter === "active") return Boolean(isActive);
    if (statusFilter === "inactive") return !isActive;
    return true;
  };

  const filteredDepartments = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return departments.filter((d) => {
      if (!matchStatus(d.active)) return false;
      if (q && !d.name.toLowerCase().includes(q)) return false;
      return true;
    });
  }, [departments, statusFilter, searchQuery]);

  const filteredCategories = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return categories.filter((c) => {
      if (!matchStatus(c.active)) return false;
      if (deptFilter && !(c.departments || []).includes(deptFilter)) return false;
      if (
        q &&
        !c.name.toLowerCase().includes(q) &&
        !(c.departments || []).some((d) => d.toLowerCase().includes(q))
      ) {
        return false;
      }
      return true;
    });
  }, [categories, statusFilter, deptFilter, searchQuery]);

  const filteredSubcategories = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return subCategories.filter((sc) => {
      if (!matchStatus(sc.active)) return false;
      if (catFilter && String(sc.category_id) !== String(catFilter)) return false;
      if (
        q &&
        !sc.name.toLowerCase().includes(q) &&
        !(sc.category_name || "").toLowerCase().includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [subCategories, statusFilter, catFilter, searchQuery]);

  const filteredItems = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return items.filter((it) => {
      if (!matchStatus(it.active)) return false;
      if (catFilter && String(it.category_id) !== String(catFilter)) return false;
      if (subFilter && String(it.sub_category_id) !== String(subFilter)) return false;
      if (
        q &&
        !it.name.toLowerCase().includes(q) &&
        !(it.sub_category_name || "").toLowerCase().includes(q) &&
        !(it.category_name || "").toLowerCase().includes(q)
      ) {
        return false;
      }
      return true;
    });
  }, [items, statusFilter, catFilter, subFilter, searchQuery]);

  const currentList =
    activeTab === "departments"
      ? filteredDepartments
      : activeTab === "categories"
      ? filteredCategories
      : activeTab === "subcategories"
      ? filteredSubcategories
      : filteredItems;

  const totalPages = Math.max(1, Math.ceil(currentList.length / pageSize));
  const safePage = Math.min(page, totalPages);
  const pagedRows = currentList.slice((safePage - 1) * pageSize, safePage * pageSize);

  const activeDepartmentOptions = useMemo(
    () => departments.filter((d) => d.active).map((d) => ({ value: d.name, label: d.name })),
    [departments]
  );
  const nonOthersCategoryOptions = useMemo(
    () =>
      categories
        .filter((c) => c.active && c.name.trim().toLowerCase() !== "others")
        .map((c) => ({ value: Number(c.category_id), label: c.name })),
    [categories]
  );

  const modalSubsForParentCat = useMemo(
    () =>
      subCategories.filter(
        (s) =>
          String(s.category_id) === String(formParentCatId) &&
          (s.active || String(s.sub_category_id) === String(formParentSubId))
      ),
    [subCategories, formParentCatId, formParentSubId]
  );

  const filterSubsForCat = useMemo(
    () =>
      catFilter
        ? subCategories.filter((s) => String(s.category_id) === String(catFilter))
        : subCategories,
    [subCategories, catFilter]
  );

  // Determine if current modal record can be deleted
  const deleteGuard = useMemo(() => {
    if (!modal || modal.mode !== "edit" || !modal.record) return { canDelete: false, reason: "" };
    if (modal.type === "department") {
      const empCnt = modalDeptEmployees.length || modal.record.employee_count || 0;
      if (empCnt > 0) {
        return {
          canDelete: false,
          reason: `Cannot delete because ${empCnt} employee(s) are assigned. Update their department first.`,
        };
      }
      if (soleCategoriesForDept.length > 0) {
        return {
          canDelete: false,
          reason: `Cannot delete because it is the only mapped support department for ${soleCategoriesForDept
            .map((c) => c.name)
            .join(", ")}.`,
        };
      }
      return { canDelete: true, reason: "" };
    }
    if (modal.type === "category") {
      const activeTk = modal.record.active_ticket_count ?? 0;
      if (activeTk > 0) {
        return {
          canDelete: false,
          reason: `Cannot delete because ${activeTk} active (unresolved) ticket(s) reference this category.`,
        };
      }
      return { canDelete: true, reason: "" };
    }
    return { canDelete: true, reason: "" };
  }, [modal, modalDeptEmployees, soleCategoriesForDept]);

  return (
    <div className="space-y-5">
      {/* Header */}
      <div>
        <h1 className="text-2xl font-bold text-slate-900 tracking-tight">Master Data</h1>
        <p className="text-sm text-slate-500 mt-0.5">
          Manage departments, categories, subcategories, and items across the ticketing system.
        </p>
      </div>

      {/* Top 4 Tabs (clean full-width row, no cramped filters beside it) */}
      <div className="flex items-center justify-between gap-3 flex-wrap">
        <div className="inline-flex bg-slate-100 p-1 rounded-xl gap-1">
          {TABS.map((t) => {
            const Icon = t.icon;
            const active = activeTab === t.key;
            return (
              <button
                key={t.key}
                type="button"
                onClick={() => {
                  setActiveTab(t.key);
                  setSearchQuery("");
                  setDeptFilter("");
                  setCatFilter("");
                  setSubFilter("");
                  setExpandedDeptId(null);
                }}
                className={`cursor-pointer inline-flex items-center gap-2 px-4 py-2 rounded-lg text-sm font-semibold whitespace-nowrap transition-all ${
                  active
                    ? "bg-white text-indigo-700 shadow-sm"
                    : "text-slate-600 hover:text-slate-900"
                }`}
              >
                <Icon className="w-4 h-4" />
                {t.label}
              </button>
            );
          })}
        </div>
      </div>

      {/* UNIFIED TABLE CARD */}
      <div className="bg-white rounded-2xl border border-slate-200/80 shadow-sm overflow-hidden">
        <div className="px-5 py-4 border-b border-slate-100 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2.5">
            <h2 className="text-base font-bold text-slate-900 capitalize">{activeTab}</h2>
            <span className="px-2.5 py-0.5 rounded-full text-xs font-bold bg-indigo-50 text-indigo-700">
              {currentList.length}
            </span>
          </div>
          <button
            type="button"
            onClick={() => {
              if (activeTab === "departments") openDeptModal(null);
              else if (activeTab === "categories") openCatModal(null);
              else if (activeTab === "subcategories") openSubModal(null);
              else openItemModal(null);
            }}
            className="inline-flex items-center gap-1.5 px-3.5 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-sm font-semibold shadow-sm transition-colors cursor-pointer"
          >
            <Plus className="w-4 h-4" />
            Add{" "}
            {activeTab === "departments"
              ? "Department"
              : activeTab === "categories"
              ? "Category"
              : activeTab === "subcategories"
              ? "Subcategory"
              : "Item"}
          </button>
        </div>

        <div className="overflow-x-auto">
          {/* DEPARTMENTS TABLE */}
          {activeTab === "departments" && (
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="bg-slate-50/80 border-b border-slate-100 text-[11px] font-bold uppercase tracking-wider text-slate-500">
                  <th className="py-3 px-5">Department Name</th>
                  <th className="py-3 px-5">Member Count</th>
                  <th className="py-3 px-5">Status</th>
                  <th className="py-3 px-5 text-right w-20">Edit</th>
                </tr>
                <tr className="bg-white border-b border-slate-100">
                  <th className="py-2 px-5">
                    <div className="relative max-w-xs">
                      <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                      <input
                        type="text"
                        value={searchQuery}
                        onChange={(e) => setSearchQuery(e.target.value)}
                        placeholder="Filter department..."
                        className="w-full pl-8 pr-2.5 py-1.5 text-xs font-normal rounded-lg border border-slate-200 bg-slate-50/60 text-slate-900 placeholder:text-slate-400 focus:outline-none focus:bg-white focus:border-indigo-500"
                      />
                    </div>
                  </th>
                  <th className="py-2 px-5" />
                  <th className="py-2 px-5">
                    <select
                      value={statusFilter}
                      onChange={(e) => setStatusFilter(e.target.value)}
                      className="cursor-pointer px-2.5 py-1.5 text-xs font-medium rounded-lg border border-slate-200 bg-slate-50/60 text-slate-700 focus:outline-none focus:bg-white focus:border-indigo-500"
                    >
                      <option value="active">Active Only</option>
                      <option value="inactive">Inactive Only</option>
                      <option value="all">All</option>
                    </select>
                  </th>
                  <th className="py-2 px-5" />
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 text-sm">
                {deptLoading ? (
                  <tr>
                    <td colSpan={4} className="py-10 text-center text-slate-400">
                      Loading departments...
                    </td>
                  </tr>
                ) : pagedRows.length === 0 ? (
                  <tr>
                    <td colSpan={4} className="py-10 text-center text-slate-400">
                      No departments found.
                    </td>
                  </tr>
                ) : (
                  pagedRows.map((d) => {
                    const isExpanded = expandedDeptId === d.department_id;
                    const mappedCats = Array.isArray(d.mapped_categories) ? d.mapped_categories : [];
                    return (
                      <React.Fragment key={d.department_id}>
                        <tr
                          onClick={() => handleToggleDeptRow(d)}
                          className={`cursor-pointer hover:bg-slate-50/90 transition-colors ${
                            !d.active ? "opacity-60" : ""
                          } ${isExpanded ? "bg-indigo-50/30" : ""}`}
                        >
                          <td className="py-3.5 px-5">
                            <div className="flex items-center gap-3">
                              {isExpanded ? (
                                <ChevronDown className="w-4 h-4 text-indigo-600 shrink-0" />
                              ) : (
                                <ChevronRight className="w-4 h-4 text-slate-400 shrink-0" />
                              )}
                              <div className="w-9 h-9 rounded-xl bg-indigo-50 text-indigo-700 font-bold text-xs grid place-items-center shrink-0">
                                {getInitials(d.name)}
                              </div>
                              <div>
                                <div className="font-semibold text-slate-900">{d.name}</div>
                                <div className="text-xs text-slate-400">
                                  Click row to view mapped categories &amp; employees
                                </div>
                              </div>
                            </div>
                          </td>
                          <td className="py-3.5 px-5">
                            <span className="inline-flex items-center gap-1.5 px-2.5 py-1 rounded-lg bg-slate-100 text-slate-700 text-xs font-semibold">
                              <Users className="w-3.5 h-3.5 text-slate-500" />
                              {d.employee_count ?? 0}{" "}
                              {(d.employee_count ?? 0) === 1 ? "member" : "members"}
                            </span>
                          </td>
                          <td className="py-3.5 px-5">
                            <span
                              className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-bold ${
                                d.active
                                  ? "bg-emerald-50 text-emerald-700"
                                  : "bg-slate-100 text-slate-500"
                              }`}
                            >
                              <span
                                className={`w-1.5 h-1.5 rounded-full ${
                                  d.active ? "bg-emerald-500" : "bg-slate-400"
                                }`}
                              />
                              {d.active ? "Active" : "Inactive"}
                            </span>
                          </td>
                          <td
                            className="py-3.5 px-5 text-right"
                            onClick={(e) => e.stopPropagation()}
                          >
                            <button
                              type="button"
                              onClick={() => openDeptModal(d)}
                              title={`Edit ${d.name}`}
                              className="inline-grid place-items-center w-8 h-8 rounded-lg border border-slate-200 bg-white text-slate-500 hover:text-indigo-600 hover:border-indigo-300 hover:bg-indigo-50 transition-all cursor-pointer"
                            >
                              <Pencil className="w-4 h-4" />
                            </button>
                          </td>
                        </tr>

                        {isExpanded && (
                          <tr className="bg-slate-50/70">
                            <td colSpan={4} className="px-6 py-4 space-y-4">
                              {/* Mapped Categories */}
                              <div>
                                <div className="text-[11px] font-bold uppercase tracking-wider text-slate-500 mb-2">
                                  Mapped Categories ({mappedCats.length})
                                </div>
                                <div className="flex flex-wrap gap-1.5">
                                  {mappedCats.length > 0 ? (
                                    mappedCats.map((c) => (
                                      <span
                                        key={c.category_id}
                                        className="px-2.5 py-1 rounded-full text-xs font-semibold bg-sky-50 text-sky-700 border border-sky-200"
                                      >
                                        {c.name}
                                      </span>
                                    ))
                                  ) : (
                                    <span className="text-xs text-slate-400">
                                      No categories mapped to this department.
                                    </span>
                                  )}
                                </div>
                              </div>

                              {/* Employees List (Managers first) */}
                              <div>
                                <div className="text-[11px] font-bold uppercase tracking-wider text-slate-500 mb-2">
                                  Employees ({expandedDeptEmployees.length}) 
                                </div>
                                {expandedDeptLoading ? (
                                  <div className="text-xs text-slate-400">Loading employees...</div>
                                ) : expandedDeptEmployees.length === 0 ? (
                                  <div className="text-xs text-slate-400">
                                    No employees assigned to this department.
                                  </div>
                                ) : (
                                  <div className="grid grid-cols-1 md:grid-cols-2 gap-2">
                                    {expandedDeptEmployees.map((emp) => (
                                      <div
                                        key={emp.employee_id}
                                        className="flex items-center justify-between gap-2 p-2.5 rounded-xl bg-white border border-slate-200"
                                      >
                                        <div className="min-w-0">
                                          <div className="flex items-center gap-1.5">
                                            <span className="text-xs font-bold text-slate-900 truncate">
                                              {emp.name}
                                            </span>
                                            {emp.role === "Approver" && (
                                              <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full text-[10px] font-bold bg-indigo-50 text-indigo-700">
                                                <ShieldCheck className="w-3 h-3" />
                                                Manager · {emp.direct_report_count ?? 0} reports
                                              </span>
                                            )}
                                          </div>
                                          <div className="text-[11px] text-slate-500 truncate">
                                            {emp.role}
                                            {emp.manager_name ? ` · Reports to ${emp.manager_name}` : ""}
                                          </div>
                                        </div>
                                        <button
                                          type="button"
                                          onClick={() => openUpdateEmployeeModal(emp, d.department_id)}
                                          title={`Update ${emp.name}'s department`}
                                          className="cursor-pointer inline-grid place-items-center w-7 h-7 rounded-lg border border-slate-200 bg-white text-slate-500 hover:text-indigo-600 hover:border-indigo-300 hover:bg-indigo-50 shrink-0"
                                        >
                                          <Pencil className="w-3.5 h-3.5" />
                                        </button>
                                      </div>
                                    ))}
                                  </div>
                                )}
                              </div>
                            </td>
                          </tr>
                        )}
                      </React.Fragment>
                    );
                  })
                )}
              </tbody>
            </table>
          )}

          {/* CATEGORIES TABLE */}
          {activeTab === "categories" && (
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="bg-slate-50/80 border-b border-slate-100 text-[11px] font-bold uppercase tracking-wider text-slate-500">
                  <th className="py-3 px-5">Category</th>
                  <th className="py-3 px-5">Mapped Departments</th>
                  <th className="py-3 px-5">Tickets</th>
                  <th className="py-3 px-5">Status</th>
                  <th className="py-3 px-5 text-right w-20">Edit</th>
                </tr>
                <tr className="bg-white border-b border-slate-100">
                  <th className="py-2 px-5">
                    <div className="relative max-w-xs">
                      <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                      <input
                        type="text"
                        value={searchQuery}
                        onChange={(e) => setSearchQuery(e.target.value)}
                        placeholder="Filter category..."
                        className="w-full pl-8 pr-2.5 py-1.5 text-xs font-normal rounded-lg border border-slate-200 bg-slate-50/60 text-slate-900 placeholder:text-slate-400 focus:outline-none focus:bg-white focus:border-indigo-500"
                      />
                    </div>
                  </th>
                  <th className="py-2 px-5">
                    <select
                      value={deptFilter}
                      onChange={(e) => setDeptFilter(e.target.value)}
                      className="cursor-pointer px-2.5 py-1.5 text-xs font-medium rounded-lg border border-slate-200 bg-slate-50/60 text-slate-700 focus:outline-none focus:bg-white focus:border-indigo-500"
                    >
                      <option value="">All Departments</option>
                      {departments
                        .filter((d) => d.active)
                        .map((d) => (
                          <option key={d.department_id} value={d.name}>
                            {d.name}
                          </option>
                        ))}
                    </select>
                  </th>
                  <th className="py-2 px-5" />
                  <th className="py-2 px-5">
                    <select
                      value={statusFilter}
                      onChange={(e) => setStatusFilter(e.target.value)}
                      className="cursor-pointer px-2.5 py-1.5 text-xs font-medium rounded-lg border border-slate-200 bg-slate-50/60 text-slate-700 focus:outline-none focus:bg-white focus:border-indigo-500"
                    >
                      <option value="active">Active Only</option>
                      <option value="inactive">Inactive Only</option>
                      <option value="all">All</option>
                    </select>
                  </th>
                  <th className="py-2 px-5" />
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 text-sm">
                {hierarchyLoading ? (
                  <tr>
                    <td colSpan={5} className="py-10 text-center text-slate-400">
                      Loading categories...
                    </td>
                  </tr>
                ) : pagedRows.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="py-10 text-center text-slate-400">
                      No categories found.
                    </td>
                  </tr>
                ) : (
                  pagedRows.map((c) => {
                    const isOthers = c.name.trim().toLowerCase() === "others";
                    const depts = Array.isArray(c.departments) ? c.departments : [];
                    return (
                      <tr
                        key={c.category_id}
                        className={`hover:bg-slate-50/80 transition-colors ${!c.active ? "opacity-60" : ""}`}
                      >
                        <td className="py-3.5 px-5 font-semibold text-slate-900">
                          <div className="flex items-center gap-2">
                            {isOthers && <Lock className="w-3.5 h-3.5 text-amber-500" />}
                            <span>{c.name}</span>
                          </div>
                        </td>
                        <td className="py-3.5 px-5">
                          <div className="flex flex-wrap gap-1.5">
                            {isOthers ? (
                              <span className="px-2.5 py-0.5 rounded-full text-xs font-semibold bg-amber-50 text-amber-700">
                                All Support Teams
                              </span>
                            ) : depts.length > 0 ? (
                              depts.map((dept) => (
                                <span
                                  key={dept}
                                  className="px-2.5 py-0.5 rounded-full text-xs font-semibold bg-sky-50 text-sky-700 border border-sky-100"
                                >
                                  {dept}
                                </span>
                              ))
                            ) : (
                              <span className="text-xs text-slate-400">Unmapped</span>
                            )}
                          </div>
                        </td>
                        <td className="py-3.5 px-5">
                          <span className="px-2.5 py-0.5 rounded-full text-xs font-semibold bg-slate-100 text-slate-700">
                            {c.ticket_count ?? 0}
                          </span>
                        </td>
                        <td className="py-3.5 px-5">
                          <span
                            className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-bold ${
                              c.active ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-500"
                            }`}
                          >
                            <span
                              className={`w-1.5 h-1.5 rounded-full ${
                                c.active ? "bg-emerald-500" : "bg-slate-400"
                              }`}
                            />
                            {c.active ? "Active" : "Inactive"}
                          </span>
                        </td>
                        <td className="py-3.5 px-5 text-right">
                          <button
                            type="button"
                            onClick={() => openCatModal(c)}
                            title={`Edit ${c.name}`}
                            className="cursor-pointer inline-grid place-items-center w-8 h-8 rounded-lg border border-slate-200 bg-white text-slate-500 hover:text-indigo-600 hover:border-indigo-300 hover:bg-indigo-50"
                          >
                            <Pencil className="w-4 h-4" />
                          </button>
                        </td>
                      </tr>
                    );
                  })
                )}
              </tbody>
            </table>
          )}

          {/* SUBCATEGORIES TABLE */}
          {activeTab === "subcategories" && (
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="bg-slate-50/80 border-b border-slate-100 text-[11px] font-bold uppercase tracking-wider text-slate-500">
                  <th className="py-3 px-5">Subcategory</th>
                  <th className="py-3 px-5">Parent Category</th>
                  <th className="py-3 px-5">Items</th>
                  <th className="py-3 px-5">Status</th>
                  <th className="py-3 px-5 text-right w-20">Edit</th>
                </tr>
                <tr className="bg-white border-b border-slate-100">
                  <th className="py-2 px-5">
                    <div className="relative max-w-xs">
                      <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                      <input
                        type="text"
                        value={searchQuery}
                        onChange={(e) => setSearchQuery(e.target.value)}
                        placeholder="Filter subcategory..."
                        className="w-full pl-8 pr-2.5 py-1.5 text-xs font-normal rounded-lg border border-slate-200 bg-slate-50/60 text-slate-900 placeholder:text-slate-400 focus:outline-none focus:bg-white focus:border-indigo-500"
                      />
                    </div>
                  </th>
                  <th className="py-2 px-5">
                    <select
                      value={catFilter}
                      onChange={(e) => {
                        setCatFilter(e.target.value);
                        setSubFilter("");
                      }}
                      className="cursor-pointer px-2.5 py-1.5 text-xs font-medium rounded-lg border border-slate-200 bg-slate-50/60 text-slate-700 focus:outline-none focus:bg-white focus:border-indigo-500"
                    >
                      <option value="">All Categories</option>
                      {categories.map((c) => (
                        <option key={c.category_id} value={c.category_id}>
                          {c.name}
                        </option>
                      ))}
                    </select>
                  </th>
                  <th className="py-2 px-5" />
                  <th className="py-2 px-5">
                    <select
                      value={statusFilter}
                      onChange={(e) => setStatusFilter(e.target.value)}
                      className="cursor-pointer px-2.5 py-1.5 text-xs font-medium rounded-lg border border-slate-200 bg-slate-50/60 text-slate-700 focus:outline-none focus:bg-white focus:border-indigo-500"
                    >
                      <option value="active">Active Only</option>
                      <option value="inactive">Inactive Only</option>
                      <option value="all">All</option>
                    </select>
                  </th>
                  <th className="py-2 px-5" />
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 text-sm">
                {pagedRows.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="py-10 text-center text-slate-400">
                      No subcategories found.
                    </td>
                  </tr>
                ) : (
                  pagedRows.map((sc) => (
                    <tr
                      key={sc.sub_category_id}
                      className={`hover:bg-slate-50/80 transition-colors ${!sc.active ? "opacity-60" : ""}`}
                    >
                      <td className="py-3.5 px-5 font-semibold text-slate-900">{sc.name}</td>
                      <td className="py-3.5 px-5">
                        <span className="px-2.5 py-0.5 rounded-full text-xs font-semibold bg-indigo-50 text-indigo-700">
                          {sc.category_name || "—"}
                        </span>
                      </td>
                      <td className="py-3.5 px-5">
                        <span className="px-2.5 py-0.5 rounded-full text-xs font-semibold bg-slate-100 text-slate-700">
                          {sc.item_count ?? 0}
                        </span>
                      </td>
                      <td className="py-3.5 px-5">
                        <span
                          className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-bold ${
                            sc.active ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-500"
                          }`}
                        >
                          <span
                            className={`w-1.5 h-1.5 rounded-full ${
                              sc.active ? "bg-emerald-500" : "bg-slate-400"
                            }`}
                          />
                          {sc.active ? "Active" : "Inactive"}
                        </span>
                      </td>
                      <td className="py-3.5 px-5 text-right">
                        <button
                          type="button"
                          onClick={() => openSubModal(sc)}
                          title={`Edit ${sc.name}`}
                          className="cursor-pointer inline-grid place-items-center w-8 h-8 rounded-lg border border-slate-200 bg-white text-slate-500 hover:text-indigo-600 hover:border-indigo-300 hover:bg-indigo-50"
                        >
                          <Pencil className="w-4 h-4" />
                        </button>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          )}

          {/* ITEMS TABLE */}
          {activeTab === "items" && (
            <table className="w-full text-left border-collapse">
              <thead>
                <tr className="bg-slate-50/80 border-b border-slate-100 text-[11px] font-bold uppercase tracking-wider text-slate-500">
                  <th className="py-3 px-5">Item</th>
                  <th className="py-3 px-5">Subcategory</th>
                  <th className="py-3 px-5">Category</th>
                  <th className="py-3 px-5">Status</th>
                  <th className="py-3 px-5 text-right w-20">Edit</th>
                </tr>
                <tr className="bg-white border-b border-slate-100">
                  <th className="py-2 px-5">
                    <div className="relative max-w-xs">
                      <Search className="w-3.5 h-3.5 text-slate-400 absolute left-2.5 top-1/2 -translate-y-1/2" />
                      <input
                        type="text"
                        value={searchQuery}
                        onChange={(e) => setSearchQuery(e.target.value)}
                        placeholder="Filter item..."
                        className="w-full pl-8 pr-2.5 py-1.5 text-xs font-normal rounded-lg border border-slate-200 bg-slate-50/60 text-slate-900 placeholder:text-slate-400 focus:outline-none focus:bg-white focus:border-indigo-500"
                      />
                    </div>
                  </th>
                  <th className="py-2 px-5">
                    <select
                      value={subFilter}
                      onChange={(e) => setSubFilter(e.target.value)}
                      className="cursor-pointer px-2.5 py-1.5 text-xs font-medium rounded-lg border border-slate-200 bg-slate-50/60 text-slate-700 focus:outline-none focus:bg-white focus:border-indigo-500 max-w-[180px]"
                    >
                      <option value="">All Subcategories</option>
                      {filterSubsForCat.map((s) => (
                        <option key={s.sub_category_id} value={s.sub_category_id}>
                          {s.name}
                        </option>
                      ))}
                    </select>
                  </th>
                  <th className="py-2 px-5">
                    <select
                      value={catFilter}
                      onChange={(e) => {
                        setCatFilter(e.target.value);
                        setSubFilter("");
                      }}
                      className="cursor-pointer px-2.5 py-1.5 text-xs font-medium rounded-lg border border-slate-200 bg-slate-50/60 text-slate-700 focus:outline-none focus:bg-white focus:border-indigo-500 max-w-[180px]"
                    >
                      <option value="">All Categories</option>
                      {categories.map((c) => (
                        <option key={c.category_id} value={c.category_id}>
                          {c.name}
                        </option>
                      ))}
                    </select>
                  </th>
                  <th className="py-2 px-5">
                    <select
                      value={statusFilter}
                      onChange={(e) => setStatusFilter(e.target.value)}
                      className="cursor-pointer px-2.5 py-1.5 text-xs font-medium rounded-lg border border-slate-200 bg-slate-50/60 text-slate-700 focus:outline-none focus:bg-white focus:border-indigo-500"
                    >
                      <option value="active">Active Only</option>
                      <option value="inactive">Inactive Only</option>
                      <option value="all">All</option>
                    </select>
                  </th>
                  <th className="py-2 px-5" />
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-100 text-sm">
                {pagedRows.length === 0 ? (
                  <tr>
                    <td colSpan={5} className="py-10 text-center text-slate-400">
                      No items found.
                    </td>
                  </tr>
                ) : (
                  pagedRows.map((it) => (
                    <tr
                      key={it.item_id}
                      className={`hover:bg-slate-50/80 transition-colors ${!it.active ? "opacity-60" : ""}`}
                    >
                      <td className="py-3.5 px-5 font-semibold text-slate-900">{it.name}</td>
                      <td className="py-3.5 px-5 text-slate-700">{it.sub_category_name || "—"}</td>
                      <td className="py-3.5 px-5">
                        <span className="px-2.5 py-0.5 rounded-full text-xs font-semibold bg-indigo-50 text-indigo-700">
                          {it.category_name || "—"}
                        </span>
                      </td>
                      <td className="py-3.5 px-5">
                        <span
                          className={`inline-flex items-center gap-1.5 px-2.5 py-1 rounded-full text-xs font-bold ${
                            it.active ? "bg-emerald-50 text-emerald-700" : "bg-slate-100 text-slate-500"
                          }`}
                        >
                          <span
                            className={`w-1.5 h-1.5 rounded-full ${
                              it.active ? "bg-emerald-500" : "bg-slate-400"
                            }`}
                          />
                          {it.active ? "Active" : "Inactive"}
                        </span>
                      </td>
                      <td className="py-3.5 px-5 text-right">
                        <button
                          type="button"
                          onClick={() => openItemModal(it)}
                          title={`Edit ${it.name}`}
                          className="cursor-pointer inline-grid place-items-center w-8 h-8 rounded-lg border border-slate-200 bg-white text-slate-500 hover:text-indigo-600 hover:border-indigo-300 hover:bg-indigo-50"
                        >
                          <Pencil className="w-4 h-4" />
                        </button>
                      </td>
                    </tr>
                  ))
                )}
              </tbody>
            </table>
          )}
        </div>

        <PaginationBar
          page={safePage}
          totalPages={totalPages}
          totalItems={currentList.length}
          pageSize={pageSize}
          onPageSizeChange={(nextSize) => {
            setPageSize(nextSize);
            setPage(1);
          }}
          onPageChange={setPage}
        />
      </div>

      {/* UNIFIED MASTER DATA ADD / EDIT MODAL */}
      {modal && (
        <div
          className="fixed inset-0 z-40 bg-slate-900/50 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={(e) => {
            if (e.target === e.currentTarget) closeModal();
          }}
        >
          <div className="bg-white rounded-2xl shadow-2xl w-full max-w-lg min-h-[340px] max-h-[92vh] flex flex-col overflow-hidden">
            <div className="flex items-center justify-between px-6 py-4 border-b border-slate-100 shrink-0">
              <h3 className="text-lg font-bold text-slate-900">
                {modal.mode === "edit" ? "Manage" : "Add"}{" "}
                {modal.type === "department"
                  ? "Department"
                  : modal.type === "category"
                  ? "Category"
                  : modal.type === "subcategory"
                  ? "Subcategory"
                  : "Item"}
              </h3>
              <button
                type="button"
                onClick={() => closeModal()}
                className="cursor-pointer p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <div className="px-6 py-5 overflow-y-auto flex-1 space-y-5">
            {apiError && (
              <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-red-700 text-xs font-medium">
                {apiError}
              </div>
            )}

            <form onSubmit={handleSaveModal} className="space-y-4">
              {/* Parent Category selector for Subcategory & Item */}
              {(modal.type === "subcategory" || modal.type === "item") && (
                <div>
                  <label className="block text-xs font-bold uppercase tracking-wider text-slate-500 mb-1.5">
                    Parent Category *
                  </label>
                  <select
                    value={formParentCatId}
                    onChange={(e) => {
                      const nextCat = e.target.value;
                      setFormParentCatId(nextCat);
                      if (modal.type === "item") {
                        const subs = subCategories.filter((s) => String(s.category_id) === nextCat);
                        setFormParentSubId(subs[0] ? String(subs[0].sub_category_id) : "");
                      }
                    }}
                    className="cursor-pointer w-full px-3.5 py-2.5 rounded-xl border border-slate-200 bg-white text-slate-900 text-sm focus:outline-none focus:border-indigo-500"
                  >
                    {categories
                      .filter((c) => c.active || String(c.category_id) === String(formParentCatId))
                      .map((c) => (
                        <option key={c.category_id} value={c.category_id}>
                          {c.name}
                        </option>
                      ))}
                  </select>
                </div>
              )}

              {/* Parent Subcategory selector for Item */}
              {modal.type === "item" && (
                <div>
                  <label className="block text-xs font-bold uppercase tracking-wider text-slate-500 mb-1.5">
                    Parent Subcategory *
                  </label>
                  <select
                    value={formParentSubId}
                    onChange={(e) => setFormParentSubId(e.target.value)}
                    className="cursor-pointer w-full px-3.5 py-2.5 rounded-xl border border-slate-200 bg-white text-slate-900 text-sm focus:outline-none focus:border-indigo-500"
                  >
                    {modalSubsForParentCat.length === 0 ? (
                      <option value="">No subcategories in selected category</option>
                    ) : (
                      modalSubsForParentCat.map((s) => (
                        <option key={s.sub_category_id} value={s.sub_category_id}>
                          {s.name}
                        </option>
                      ))
                    )}
                  </select>
                </div>
              )}

              {/* Name Input */}
              <div>
                <label className="block text-xs font-bold uppercase tracking-wider text-slate-500 mb-1.5">
                  Name *
                </label>
                <input
                  type="text"
                  value={formName}
                  disabled={
                    modal.type === "category" &&
                    modal.record?.name?.trim().toLowerCase() === "others"
                  }
                  onChange={(e) => {
                    setFormName(e.target.value);
                    if (formError) setFormError("");
                  }}
                  placeholder={`Enter ${modal.type} name...`}
                  className={`w-full px-3.5 py-2.5 rounded-xl border text-sm bg-white text-slate-900 placeholder:text-slate-400 disabled:bg-slate-100 disabled:text-slate-500 focus:outline-none focus:ring-2 ${
                    formError
                      ? "border-red-400 focus:ring-red-100"
                      : "border-slate-200 focus:border-indigo-500 focus:ring-indigo-100"
                  }`}
                />
                {formError && (
                  <p className="mt-1.5 text-xs font-medium text-red-600">
                    {formError}
                  </p>
                )}
              </div>

              {/* Department -> Mapped Categories Multi-Choice Dropdown */}
              {modal.type === "department" && (
                <MultiSelectDropdown
                  label="Mapped Categories"
                  placeholder="Select categories handled by this department..."
                  options={nonOthersCategoryOptions}
                  selectedValues={formSelectedIds}
                  onToggle={(val) =>
                    setFormSelectedIds((prev) =>
                      prev.includes(val) ? prev.filter((x) => x !== val) : [...prev, val]
                    )
                  }
                  error={formMappingError}
                />
              )}

              {/* Category -> Mapped Departments Multi-Choice Dropdown */}
              {modal.type === "category" &&
                modal.record?.name?.trim().toLowerCase() !== "others" && (
                  <MultiSelectDropdown
                    label="Mapped Support Departments *"
                    placeholder="Select support departments..."
                    options={activeDepartmentOptions}
                    selectedValues={formSelectedIds}
                    onToggle={(val) => {
                      setFormSelectedIds((prev) =>
                        prev.includes(val) ? prev.filter((x) => x !== val) : [...prev, val]
                      );
                      if (formMappingError) setFormMappingError("");
                    }}
                    error={formMappingError}
                  />
                )}

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => closeModal({ discardDraft: true })}
                  className="cursor-pointer px-4 py-2 rounded-xl border border-slate-200 bg-white text-slate-700 text-sm font-semibold hover:bg-slate-50"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={
                    saving ||
                    (modal.type === "category" &&
                      modal.record?.name?.trim().toLowerCase() === "others")
                  }
                  className="cursor-pointer disabled:cursor-not-allowed px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 disabled:opacity-50 text-white text-sm font-semibold shadow-sm"
                >
                  {saving ? "Saving..." : modal.mode === "edit" ? "Update" : "Create"}
                </button>
              </div>
            </form>

            {/* EDIT-ONLY: EMPLOYEES LIST (for Department) + CONDITIONAL DEACTIVATE / DELETE */}
            {modal.mode === "edit" && modal.record && (
              <div className="border-t border-slate-200 pt-4 space-y-3">
                {/* Department Employees List with Edit icon (Managers first) */}
                {modal.type === "department" && (
                  <div className="space-y-2">
                    <div className="text-[11px] font-bold uppercase tracking-wider text-slate-500">
                      Employees in {modal.record.name} ({modalDeptEmployees.length})
                    </div>
                    {modalDeptEmpsLoading ? (
                      <div className="text-xs text-slate-400">Loading employees...</div>
                    ) : modalDeptEmployees.length === 0 ? (
                      <div className="text-xs text-slate-400">
                        No employees currently assigned to this department.
                      </div>
                    ) : (
                      <div className="space-y-1.5 max-h-44 overflow-y-auto pr-1">
                        {modalDeptEmployees.map((emp) => (
                          <div
                            key={emp.employee_id}
                            className="flex items-center justify-between gap-2 p-2.5 rounded-xl bg-slate-50 border border-slate-200"
                          >
                            <div className="min-w-0">
                              <div className="flex items-center gap-1.5">
                                <span className="text-xs font-bold text-slate-900 truncate">
                                  {emp.name}
                                </span>
                                {emp.role === "Approver" && (
                                  <span className="inline-flex items-center gap-1 px-1.5 py-0.5 rounded-full text-[10px] font-bold bg-indigo-100 text-indigo-700">
                                    Manager · {emp.direct_report_count ?? 0} reports
                                  </span>
                                )}
                              </div>
                              <div className="text-[11px] text-slate-500 truncate">
                                {emp.role}
                                {emp.manager_name ? ` · Manager: ${emp.manager_name}` : ""}
                              </div>
                            </div>
                            <button
                              type="button"
                              onClick={() =>
                                openUpdateEmployeeModal(emp, modal.record.department_id)
                              }
                              title={`Edit ${emp.name}`}
                              className="inline-grid place-items-center w-7 h-7 rounded-lg border border-slate-200 bg-white text-slate-500 hover:text-indigo-600 hover:border-indigo-300 hover:bg-indigo-50 shrink-0 cursor-pointer"
                            >
                              <Pencil className="w-3.5 h-3.5" />
                            </button>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {/* Single-Child Warning */}
                {(isOnlyActiveSubInParent || isOnlyActiveItemInParent) && (
                  <div className="p-2.5 rounded-xl bg-amber-50 border border-amber-200 text-amber-800 text-xs font-medium flex items-start gap-2">
                    <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5 text-amber-600" />
                    <span>
                      Note: This is the <b>only active</b>{" "}
                      {isOnlyActiveSubInParent ? "subcategory" : "item"} under its parent. If you
                      deactivate or delete it, please add a new one.
                    </span>
                  </div>
                )}

                {/* System Others Lock */}
                {modal.type === "category" &&
                modal.record.name.trim().toLowerCase() === "others" ? (
                  <div className="p-3 rounded-xl bg-amber-50 border border-amber-200 text-amber-800 text-xs font-medium flex items-start gap-2">
                    <Lock className="w-4 h-4 shrink-0 mt-0.5" />
                    <span>
                      &ldquo;Others&rdquo; is a protected system fallback category and cannot be
                      renamed, deactivated, or deleted.
                    </span>
                  </div>
                ) : !deleteGuard.canDelete ? (
                  /* CANNOT DELETE -> SHOW DEACTIVATE ONLY WITH RED REASON NOTE */
                  <div className="p-3.5 rounded-xl border border-red-200 bg-red-50/50 space-y-2.5">
                    <div className="flex items-center justify-between gap-3">
                      <div>
                        <div className="text-sm font-bold text-slate-900">
                          {modal.record.active ? "Deactivate" : "Reactivate"}
                        </div>
                        <div className="text-xs text-red-700 font-medium mt-0.5">
                          Deactivate only — {deleteGuard.reason}
                        </div>
                      </div>
                      <button
                        type="button"
                        disabled={saving}
                        onClick={handleToggleActive}
                        className="cursor-pointer disabled:cursor-not-allowed inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-amber-300 bg-amber-50 text-amber-800 hover:bg-amber-100 disabled:opacity-45 text-xs font-bold shrink-0"
                      >
                        <Power className="w-3.5 h-3.5" />
                        {modal.record.active ? "Deactivate" : "Reactivate"}
                      </button>
                    </div>
                  </div>
                ) : (
                  /* CAN DELETE -> SHOW DEACTIVATE + DELETE WITH WARNING NOTE */
                  <div className="space-y-2.5">
                    <div className="flex items-center justify-between gap-3 p-3 rounded-xl border border-slate-200 bg-slate-50/70">
                      <div>
                        <div className="text-sm font-semibold text-slate-900">
                          {modal.record.active ? "Deactivate" : "Reactivate"}
                        </div>
                        <div className="text-xs text-slate-500">
                          {modal.record.active
                            ? "Hide from new selections while preserving history."
                            : "Make selectable again."}
                        </div>
                      </div>
                      <button
                        type="button"
                        disabled={saving}
                        onClick={handleToggleActive}
                        className="cursor-pointer disabled:cursor-not-allowed inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg border border-amber-300 bg-amber-50 text-amber-800 hover:bg-amber-100 disabled:opacity-45 text-xs font-bold shrink-0"
                      >
                        <Power className="w-3.5 h-3.5" />
                        {modal.record.active ? "Deactivate" : "Reactivate"}
                      </button>
                    </div>

                    <div className="p-3.5 rounded-xl border border-red-200 bg-red-50/50 space-y-2">
                      <div className="flex items-center justify-between gap-3">
                        <div>
                          <div className="text-sm font-bold text-red-800">Delete Permanently</div>
                          <div className="text-xs text-red-700/90">
                            {modal.type === "category"
                              ? "Deleting this category will also delete all its child subcategories and items."
                              : modal.type === "subcategory"
                              ? "Deleting this subcategory will also delete all its child items."
                              : "Removes this record permanently from the database."}
                          </div>
                        </div>
                        <button
                          type="button"
                          disabled={saving}
                          onClick={handleDelete}
                          className="cursor-pointer disabled:cursor-not-allowed inline-flex items-center gap-1.5 px-3 py-1.5 rounded-lg bg-red-600 hover:bg-red-700 disabled:opacity-50 text-white text-xs font-bold shrink-0"
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                          Delete
                        </button>
                      </div>
                    </div>
                  </div>
                )}
              </div>
            )}
            </div>
          </div>
        </div>
      )}

      {/* UPDATE EMPLOYEE MODAL (Manager-Aware Department Change) */}
      {empModal && (
        <div
          className="fixed inset-0 z-50 bg-slate-900/60 backdrop-blur-xs flex items-center justify-center p-4"
          onClick={(e) => {
            if (e.target === e.currentTarget) closeEmpModal();
          }}
        >
          <div className="bg-white rounded-2xl shadow-2xl w-full max-w-md p-6 space-y-4">
            <div className="flex items-center justify-between">
              <div>
                <h3 className="text-base font-bold text-slate-900">Update Employee Department</h3>
                <p className="text-xs text-slate-500 mt-0.5">
                  {empModal.employee.name} · {empModal.employee.role}
                </p>
              </div>
              <button
                type="button"
                onClick={() => closeEmpModal()}
                className="cursor-pointer p-1.5 rounded-lg text-slate-400 hover:text-slate-700 hover:bg-slate-100"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            {empModalError && (
              <div className="p-3 rounded-xl bg-red-50 border border-red-200 text-red-700 text-xs font-medium">
                {empModalError}
              </div>
            )}

            <form onSubmit={handleSaveEmployeeDept} className="space-y-4">
              <div>
                <label className="block text-xs font-bold uppercase tracking-wider text-slate-500 mb-1.5">
                  Department *
                </label>
                <select
                  value={empNewDept}
                  onChange={(e) => {
                    setEmpNewDept(e.target.value);
                    setEmpNewManagerId("");
                    setEmpModalError("");
                  }}
                  className="cursor-pointer w-full px-3.5 py-2.5 rounded-xl border border-slate-200 bg-white text-slate-900 text-sm focus:outline-none focus:border-indigo-500"
                >
                  {departments
                    .filter((d) => d.active)
                    .map((d) => (
                      <option key={d.department_id} value={d.name}>
                        {d.name}
                      </option>
                    ))}
                </select>
              </div>

              {/* Manager Dropdown (only for Employee role, filtered to managers in selected department) */}
              {empModal.employee.role === "Employee" && (
                <div>
                  <label className="block text-xs font-bold uppercase tracking-wider text-slate-500 mb-1.5">
                    Reporting Manager (in {empNewDept}) *
                  </label>
                  {managersInSelectedDept.length === 0 ? (
                    <div className="p-2.5 rounded-xl bg-red-50 border border-red-200 text-red-700 text-xs font-medium flex items-start gap-2">
                      <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5 text-red-600" />
                      <span>
                        No active manager (Approver) exists in <b>{empNewDept}</b>. Move or add a
                        manager to <b>{empNewDept}</b> first.
                      </span>
                    </div>
                  ) : (
                    <select
                      value={empNewManagerId}
                      onChange={(e) => {
                        setEmpNewManagerId(e.target.value);
                        setEmpModalError("");
                      }}
                      className="cursor-pointer w-full px-3.5 py-2.5 rounded-xl border border-slate-200 bg-white text-slate-900 text-sm focus:outline-none focus:border-indigo-500"
                    >
                      <option value="">Select a manager in {empNewDept}...</option>
                      {managersInSelectedDept.map((m) => (
                        <option key={m.employee_id || m.id} value={m.employee_id || m.id}>
                          {m.name} ({m.email})
                        </option>
                      ))}
                    </select>
                  )}
                </div>
              )}

              {/* Warning if moving a Manager who still has direct reports */}
              {empModal.employee.role === "Approver" &&
                (empModal.employee.direct_report_count ?? 0) > 0 &&
                empNewDept.trim().toLowerCase() !==
                  (empModal.employee.department || "").trim().toLowerCase() && (
                  <div className="p-2.5 rounded-xl bg-red-50 border border-red-200 text-red-700 text-xs font-medium flex items-start gap-2">
                    <AlertTriangle className="w-4 h-4 shrink-0 mt-0.5 text-red-600" />
                    <span>
                      This manager has <b>{empModal.employee.direct_report_count}</b> active direct
                      report(s). Reassign those employees&apos; manager before moving this manager.
                    </span>
                  </div>
                )}

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => closeEmpModal({ discardDraft: true })}
                  className="cursor-pointer px-4 py-2 rounded-xl border border-slate-200 bg-white text-slate-700 text-sm font-semibold hover:bg-slate-50"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={empSaving}
                  className="cursor-pointer disabled:cursor-not-allowed px-4 py-2 rounded-xl bg-indigo-600 hover:bg-indigo-700 disabled:opacity-50 text-white text-sm font-semibold shadow-sm"
                >
                  {empSaving ? "Updating..." : "Update Employee"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
