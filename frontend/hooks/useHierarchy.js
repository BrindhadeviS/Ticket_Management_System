// Hook to fetch Category → Sub-Category → Item hierarchy from the backend API
// Returns sorted arrays (by sort_order, then name) and a loading flag.
import { useEffect, useState, useCallback } from "react";
import { API_BASE } from "@/lib/api";

export const MASTER_DATA_UPDATED_EVENT = "tms:master-data-updated";

export function notifyMasterDataUpdated() {
  if (typeof window !== "undefined") {
    window.dispatchEvent(new CustomEvent(MASTER_DATA_UPDATED_EVENT));
  }
}

export const useHierarchy = ({ includeInactive = false } = {}) => {
  const [categories, setCategories] = useState([]);
  const [subCategories, setSubCategories] = useState([]);
  const [items, setItems] = useState([]);
  const [loading, setLoading] = useState(true);

  const fetchHierarchy = useCallback(async () => {
    try {
      const headers = {
        "Content-Type": "application/json",
      };
      const qs = includeInactive ? "?include_inactive=true" : "";

      const [catRes, subRes, itmRes] = await Promise.all([
        fetch(`${API_BASE}/categories${qs}`, { headers, credentials: "include" }).then((res) => res.json()),
        fetch(`${API_BASE}/subcategories${qs}`, { headers, credentials: "include" }).then((res) => res.json()),
        fetch(`${API_BASE}/items${qs}`, { headers, credentials: "include" }).then((res) => res.json()),
      ]);

      const sortFn = (a, b) =>
        (a.sort_order ?? 0) - (b.sort_order ?? 0) || (a.name || "").localeCompare(b.name || "");

      const catData = Array.isArray(catRes?.data) ? catRes.data : [];
      const subData = Array.isArray(subRes?.data) ? subRes.data : [];
      const itmData = Array.isArray(itmRes?.data) ? itmRes.data : [];

      setCategories(catData.sort(sortFn));
      setSubCategories(subData.sort(sortFn));
      setItems(itmData.sort(sortFn));
    } catch (e) {
      console.error("Failed to load hierarchy", e);
    } finally {
      setLoading(false);
    }
  }, [includeInactive]);

  useEffect(() => {
    fetchHierarchy();
  }, [fetchHierarchy]);

  useEffect(() => {
    if (typeof window === "undefined") return;
    const onUpdated = () => fetchHierarchy();
    window.addEventListener(MASTER_DATA_UPDATED_EVENT, onUpdated);
    return () => window.removeEventListener(MASTER_DATA_UPDATED_EVENT, onUpdated);
  }, [fetchHierarchy]);

  return { categories, subCategories, items, loading, refreshHierarchy: fetchHierarchy };
};
