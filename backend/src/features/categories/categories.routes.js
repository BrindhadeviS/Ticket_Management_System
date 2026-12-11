import { Router } from "express";
import { getCategories } from "./categories.controller.js";
import pool from "../../config/db.js";
import authMiddleware from "../../middleware/auth.middleware.js";
import roleMiddleware from "../../middleware/role.middleware.js";

const router = Router();

router.get("/", async (req, res, next) => {
  if (req.query.tree === "true") {
    return getCategories(req, res, next);
  }
  const includeInactive = req.query.include_inactive === "true";

  try {
    if (includeInactive) {
      const result = await pool.query(`
        SELECT c.*,
               COALESCE(
                 (
                   SELECT json_agg(m.department ORDER BY m.department)
                   FROM category_department_mapping m
                   WHERE m.category_id = c.category_id AND m.department IS NOT NULL
                 ),
                 '[]'::json
               ) AS departments,
               (
                 SELECT COUNT(*)::int
                 FROM tickets t
                 WHERE LOWER(TRIM(t.category)) = LOWER(TRIM(c.name))
               ) AS ticket_count,
               (
                 SELECT COUNT(*)::int
                 FROM tickets t
                 WHERE LOWER(TRIM(t.category)) = LOWER(TRIM(c.name))
                   AND LOWER(TRIM(COALESCE(t.status, ''))) NOT IN ('resolved', 'rejected')
               ) AS active_ticket_count,
               (
                 SELECT COUNT(*)::int
                 FROM sub_categories s
                 WHERE s.category_id = c.category_id
               ) AS sub_category_count,
               (
                 SELECT COUNT(*)::int
                 FROM items i
                 JOIN sub_categories s ON s.sub_category_id = i.sub_category_id
                 WHERE s.category_id = c.category_id
               ) AS item_count
        FROM categories c
        ORDER BY c.sort_order ASC, c.name ASC
      `);
      return res.json({ success: true, data: result.rows });
    }

    const result = await pool.query(
      `SELECT c.*,
              COALESCE(
                json_agg(m.department ORDER BY m.department) FILTER (WHERE m.department IS NOT NULL),
                '[]'
              ) AS departments
       FROM categories c
       LEFT JOIN category_department_mapping m ON c.category_id = m.category_id
       WHERE c.active = true
       GROUP BY c.category_id
       ORDER BY c.sort_order ASC, c.name ASC`
    );
    res.json({ success: true, data: result.rows });
  } catch (err) {
    console.error(err);
    res.status(500).json({ success: false, message: "Failed to fetch categories" });
  }
});

/**
 * Admin creates a new category.
 * Body: { name: string, active?: boolean, departments?: string[] }
 */
router.post(
  "/",
  authMiddleware,
  roleMiddleware("Admin"),
  async (req, res) => {
    const { name, active = true, departments = [] } = req.body;

    if (!name || typeof name !== "string" || !name.trim()) {
      return res.status(400).json({ success: false, message: "Category name is required." });
    }

    const trimmedName = name.trim();

    if (trimmedName.length < 2) {
      return res.status(400).json({ success: false, message: "Category name must be at least 2 characters long." });
    }

    if (trimmedName.length > 100) {
      return res.status(400).json({ success: false, message: "Category name cannot exceed 100 characters." });
    }

    const assignedDepts = Array.isArray(departments)
      ? [...new Set(departments.filter((d) => typeof d === "string" && d.trim()).map((d) => d.trim()))]
      : [];

    if (trimmedName.toLowerCase() !== "others" && assignedDepts.length === 0) {
      return res.status(400).json({ success: false, message: "Select at least one support department." });
    }

    const client = await pool.connect();
    try {
      await client.query("BEGIN");

      const existing = await client.query(
        `SELECT category_id FROM categories WHERE LOWER(TRIM(name)) = LOWER($1)`,
        [trimmedName]
      );

      if (existing.rows.length > 0) {
        await client.query("ROLLBACK");
        return res.status(409).json({ success: false, message: `Category "${trimmedName}" already exists.` });
      }

      const result = await client.query(
        `INSERT INTO categories (name, active) VALUES ($1, $2) RETURNING *`,
        [trimmedName, active]
      );
      const newCategory = result.rows[0];

      for (const dept of assignedDepts) {
        await client.query(
          `INSERT INTO category_department_mapping (category_id, department)
           VALUES ($1, $2)
           ON CONFLICT (category_id, department) DO NOTHING`,
          [newCategory.category_id, dept]
        );
      }

      await client.query("COMMIT");
      newCategory.departments = assignedDepts;
      res.status(201).json({ success: true, data: newCategory });
    } catch (err) {
      await client.query("ROLLBACK");
      console.error(err);
      if (err.code === "23505") {
        return res.status(409).json({ success: false, message: `Category "${trimmedName}" already exists.` });
      }
      res.status(500).json({ success: false, message: "Failed to create category" });
    } finally {
      client.release();
    }
  }
);

/**
 * PUT /api/categories/:id
 * Admin updates category name (cascading to tickets.category), active status, and/or mapped departments.
 * Body: { name?: string, active?: boolean, departments?: string[] }
 */
router.put(
  "/:id",
  authMiddleware,
  roleMiddleware("Admin"),
  async (req, res) => {
    const catId = Number(req.params.id);
    if (isNaN(catId)) {
      return res.status(400).json({ success: false, message: "Invalid category ID." });
    }

    const { name, active, departments } = req.body || {};
    const client = await pool.connect();

    try {
      await client.query("BEGIN");

      const currentRes = await client.query(
        `SELECT * FROM categories WHERE category_id = $1 FOR UPDATE`,
        [catId]
      );
      if (currentRes.rows.length === 0) {
        await client.query("ROLLBACK");
        return res.status(404).json({ success: false, message: "Category not found." });
      }

      const current = currentRes.rows[0];
      const isSystemOthers = current.name.trim().toLowerCase() === "others";

      let nextName = current.name;
      let nextActive = current.active;

      if (name !== undefined) {
        if (typeof name !== "string" || !name.trim()) {
          await client.query("ROLLBACK");
          return res.status(400).json({ success: false, message: "Category name is required." });
        }
        const trimmed = name.trim();
        if (isSystemOthers && trimmed.toLowerCase() !== "others") {
          await client.query("ROLLBACK");
          return res.status(400).json({ success: false, message: 'System fallback category "Others" cannot be renamed.' });
        }
        if (trimmed.length < 2) {
          await client.query("ROLLBACK");
          return res.status(400).json({ success: false, message: "Category name must be at least 2 characters long." });
        }
        if (trimmed.length > 100) {
          await client.query("ROLLBACK");
          return res.status(400).json({ success: false, message: "Category name cannot exceed 100 characters." });
        }

        const dup = await client.query(
          `SELECT category_id FROM categories WHERE LOWER(TRIM(name)) = LOWER($1) AND category_id <> $2`,
          [trimmed, catId]
        );
        if (dup.rows.length > 0) {
          await client.query("ROLLBACK");
          return res.status(409).json({ success: false, message: `Category "${trimmed}" already exists.` });
        }
        nextName = trimmed;
      }

      if (active !== undefined) {
        nextActive = Boolean(active);
        if (isSystemOthers && !nextActive) {
          await client.query("ROLLBACK");
          return res.status(400).json({ success: false, message: 'System fallback category "Others" cannot be deactivated.' });
        }
      }

      const updatedRes = await client.query(
        `UPDATE categories SET name = $1, active = $2 WHERE category_id = $3 RETURNING *`,
        [nextName, nextActive, catId]
      );

      // Cascade rename to tickets.category
      if (nextName !== current.name) {
        await client.query(
          `UPDATE tickets SET category = $1 WHERE LOWER(TRIM(category)) = LOWER(TRIM($2))`,
          [nextName, current.name]
        );
      }

      // Sync mapped departments if provided
      if (Array.isArray(departments) && !isSystemOthers) {
        const cleanDepts = [...new Set(departments.filter((d) => typeof d === "string" && d.trim()).map((d) => d.trim()))];
        if (cleanDepts.length === 0) {
          await client.query("ROLLBACK");
          return res.status(400).json({ success: false, message: "A category must be mapped to at least one support department." });
        }
        await client.query(
          `DELETE FROM category_department_mapping WHERE category_id = $1`,
          [catId]
        );
        for (const dept of cleanDepts) {
          await client.query(
            `INSERT INTO category_department_mapping (category_id, department)
             VALUES ($1, $2)
             ON CONFLICT (category_id, department) DO NOTHING`,
            [catId, dept]
          );
        }
      }

      await client.query("COMMIT");
      res.json({ success: true, data: updatedRes.rows[0] });
    } catch (err) {
      await client.query("ROLLBACK");
      console.error("Update category error:", err);
      res.status(500).json({ success: false, message: "Failed to update category." });
    } finally {
      client.release();
    }
  }
);

/**
 * DELETE /api/categories/:id
 * Admin deletes a category ONLY if 0 tickets reference it (and it is not "Others").
 * Cascade-deletes child subcategories, items, and category_department_mapping.
 */
router.delete(
  "/:id",
  authMiddleware,
  roleMiddleware("Admin"),
  async (req, res) => {
    const catId = Number(req.params.id);
    if (isNaN(catId)) {
      return res.status(400).json({ success: false, message: "Invalid category ID." });
    }

    const client = await pool.connect();
    try {
      await client.query("BEGIN");

      const currentRes = await client.query(
        `SELECT * FROM categories WHERE category_id = $1 FOR UPDATE`,
        [catId]
      );
      if (currentRes.rows.length === 0) {
        await client.query("ROLLBACK");
        return res.status(404).json({ success: false, message: "Category not found." });
      }

      const cat = currentRes.rows[0];
      if (cat.name.trim().toLowerCase() === "others") {
        await client.query("ROLLBACK");
        return res.status(400).json({ success: false, message: 'System fallback category "Others" cannot be deleted.' });
      }

      const ticketCntRes = await client.query(
        `SELECT COUNT(*)::int AS cnt
         FROM tickets
         WHERE LOWER(TRIM(category)) = LOWER(TRIM($1))
           AND LOWER(TRIM(COALESCE(status, ''))) NOT IN ('resolved', 'rejected')`,
        [cat.name]
      );
      const activeTicketCnt = ticketCntRes.rows[0]?.cnt ?? 0;
      if (activeTicketCnt > 0) {
        await client.query("ROLLBACK");
        return res.status(409).json({
          success: false,
          message: `Cannot delete "${cat.name}": ${activeTicketCnt} active (unresolved) ticket(s) reference this category. Deactivate it instead.`,
          active_ticket_count: activeTicketCnt,
        });
      }

      await client.query(`DELETE FROM category_department_mapping WHERE category_id = $1`, [catId]);
      const deleted = await client.query(
        `DELETE FROM categories WHERE category_id = $1 RETURNING *`,
        [catId]
      );

      await client.query("COMMIT");
      res.json({ success: true, message: "Category and its child subcategories/items deleted.", data: deleted.rows[0] });
    } catch (err) {
      await client.query("ROLLBACK");
      console.error("Delete category error:", err);
      res.status(500).json({ success: false, message: "Failed to delete category." });
    } finally {
      client.release();
    }
  }
);

export default router;
