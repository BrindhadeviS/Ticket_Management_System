import { Router } from "express";
import pool from "../../config/db.js";
import authMiddleware from "../../middleware/auth.middleware.js";
import roleMiddleware from "../../middleware/role.middleware.js";

const router = Router();

/**
 * Admin creates a new sub-category.
 * Body: { name: string, category_id: number, active?: boolean }
 */
router.post(
  "/",
  authMiddleware,
  roleMiddleware("Admin"),
  async (req, res) => {
    const { name, category_id, active = true } = req.body;

    if (!category_id || isNaN(Number(category_id))) {
      return res.status(400).json({ success: false, message: "A valid category_id is required." });
    }

    if (!name || typeof name !== "string" || !name.trim()) {
      return res.status(400).json({ success: false, message: "Sub-category name is required." });
    }

    const trimmedName = name.trim();

    if (trimmedName.length < 2) {
      return res.status(400).json({ success: false, message: "Sub-category name must be at least 2 characters long." });
    }

    if (trimmedName.length > 150) {
      return res.status(400).json({ success: false, message: "Sub-category name cannot exceed 150 characters." });
    }

    try {
      const parentCheck = await pool.query(
        `SELECT category_id, name FROM categories WHERE category_id = $1`,
        [category_id]
      );
      if (parentCheck.rows.length === 0) {
        return res.status(404).json({ success: false, message: "Parent category not found." });
      }

      const existing = await pool.query(
        `SELECT sub_category_id FROM sub_categories WHERE category_id = $1 AND LOWER(TRIM(name)) = LOWER($2)`,
        [category_id, trimmedName]
      );

      if (existing.rows.length > 0) {
        return res.status(409).json({
          success: false,
          message: `Sub-category "${trimmedName}" already exists under "${parentCheck.rows[0].name}".`,
        });
      }

      const result = await pool.query(
        `INSERT INTO sub_categories (name, category_id, active) VALUES ($1, $2, $3) RETURNING *`,
        [trimmedName, category_id, active]
      );
      res.status(201).json({ success: true, data: result.rows[0] });
    } catch (err) {
      console.error(err);
      if (err.code === "23505") {
        return res.status(409).json({ success: false, message: `Sub-category "${trimmedName}" already exists in this category.` });
      }
      if (err.code === "23503") {
        return res.status(404).json({ success: false, message: "Parent category not found." });
      }
      res.status(500).json({ success: false, message: "Failed to create sub-category" });
    }
  }
);

router.get("/", async (req, res) => {
  const { category_id, include_inactive } = req.query;
  const includeInactive = include_inactive === "true";

  try {
    const conditions = [];
    const params = [];

    if (category_id) {
      params.push(Number(category_id));
      conditions.push(`s.category_id = $${params.length}`);
    }
    if (!includeInactive) {
      conditions.push(`s.active = true`);
    }

    const whereClause = conditions.length > 0 ? `WHERE ${conditions.join(" AND ")}` : "";

    if (includeInactive) {
      const result = await pool.query(
        `SELECT s.*,
                c.name AS category_name,
                (SELECT COUNT(*)::int FROM items i WHERE i.sub_category_id = s.sub_category_id) AS item_count,
                (
                  SELECT COUNT(*)::int
                  FROM tickets t
                  WHERE LOWER(TRIM(t.category)) = LOWER(TRIM(c.name))
                    AND LOWER(TRIM(t.sub_category)) = LOWER(TRIM(s.name))
                ) AS ticket_count
         FROM sub_categories s
         JOIN categories c ON c.category_id = s.category_id
         ${whereClause}
         ORDER BY s.sort_order ASC, s.name ASC`,
        params
      );
      return res.json({ success: true, data: result.rows });
    }

    const result = await pool.query(
      `SELECT s.* FROM sub_categories s
       ${whereClause}
       ORDER BY s.sort_order ASC, s.name ASC`,
      params
    );
    res.json({ success: true, data: result.rows });
  } catch (err) {
    console.error(err);
    res.status(500).json({ success: false, message: "Failed to fetch sub-categories" });
  }
});

/**
 * PUT /api/subcategories/:id
 * Admin updates sub-category name (cascading to tickets.sub_category) and/or active status.
 */
router.put(
  "/:id",
  authMiddleware,
  roleMiddleware("Admin"),
  async (req, res) => {
    const subId = Number(req.params.id);
    if (isNaN(subId)) {
      return res.status(400).json({ success: false, message: "Invalid sub-category ID." });
    }

    const { name, active, category_id } = req.body || {};
    const client = await pool.connect();

    try {
      await client.query("BEGIN");

      const currentRes = await client.query(
        `SELECT s.*, c.name AS category_name
         FROM sub_categories s
         JOIN categories c ON c.category_id = s.category_id
         WHERE s.sub_category_id = $1 FOR UPDATE OF s`,
        [subId]
      );
      if (currentRes.rows.length === 0) {
        await client.query("ROLLBACK");
        return res.status(404).json({ success: false, message: "Sub-category not found." });
      }

      const current = currentRes.rows[0];
      let nextName = current.name;
      let nextActive = current.active;
      let nextCategoryId = current.category_id;
      let nextCategoryName = current.category_name;

      if (category_id !== undefined && Number(category_id) !== Number(current.category_id)) {
        const targetCatId = Number(category_id);
        if (isNaN(targetCatId)) {
          await client.query("ROLLBACK");
          return res.status(400).json({ success: false, message: "Invalid target category_id." });
        }
        const targetCatRes = await client.query(
          `SELECT category_id, name FROM categories WHERE category_id = $1`,
          [targetCatId]
        );
        if (targetCatRes.rows.length === 0) {
          await client.query("ROLLBACK");
          return res.status(404).json({ success: false, message: "Target parent category not found." });
        }
        nextCategoryId = targetCatId;
        nextCategoryName = targetCatRes.rows[0].name;
      }

      if (name !== undefined) {
        if (typeof name !== "string" || !name.trim()) {
          await client.query("ROLLBACK");
          return res.status(400).json({ success: false, message: "Sub-category name is required." });
        }
        const trimmed = name.trim();
        if (trimmed.length < 2) {
          await client.query("ROLLBACK");
          return res.status(400).json({ success: false, message: "Sub-category name must be at least 2 characters long." });
        }
        if (trimmed.length > 150) {
          await client.query("ROLLBACK");
          return res.status(400).json({ success: false, message: "Sub-category name cannot exceed 150 characters." });
        }
        nextName = trimmed;
      }

      // Check duplicate in target parent category
      const dup = await client.query(
        `SELECT sub_category_id FROM sub_categories
         WHERE category_id = $1 AND LOWER(TRIM(name)) = LOWER($2) AND sub_category_id <> $3`,
        [nextCategoryId, nextName, subId]
      );
      if (dup.rows.length > 0) {
        await client.query("ROLLBACK");
        return res.status(409).json({
          success: false,
          message: `Sub-category "${nextName}" already exists under "${nextCategoryName}".`,
        });
      }

      if (active !== undefined) {
        nextActive = Boolean(active);
      }

      const updated = await client.query(
        `UPDATE sub_categories SET name = $1, active = $2, category_id = $3 WHERE sub_category_id = $4 RETURNING *`,
        [nextName, nextActive, nextCategoryId, subId]
      );

      if (nextName !== current.name || nextCategoryName !== current.category_name) {
        await client.query(
          `UPDATE tickets
           SET category = $1, sub_category = $2
           WHERE LOWER(TRIM(category)) = LOWER(TRIM($3))
             AND LOWER(TRIM(sub_category)) = LOWER(TRIM($4))`,
          [nextCategoryName, nextName, current.category_name, current.name]
        );
      }

      await client.query("COMMIT");
      res.json({ success: true, data: updated.rows[0] });
    } catch (err) {
      await client.query("ROLLBACK");
      console.error("Update sub-category error:", err);
      res.status(500).json({ success: false, message: "Failed to update sub-category." });
    } finally {
      client.release();
    }
  }
);

/**
 * DELETE /api/subcategories/:id
 * Admin deletes a sub-category (and its child items). Existing tickets keep their text values.
 */
router.delete(
  "/:id",
  authMiddleware,
  roleMiddleware("Admin"),
  async (req, res) => {
    const subId = Number(req.params.id);
    if (isNaN(subId)) {
      return res.status(400).json({ success: false, message: "Invalid sub-category ID." });
    }

    try {
      const deleted = await pool.query(
        `DELETE FROM sub_categories WHERE sub_category_id = $1 RETURNING *`,
        [subId]
      );
      if (deleted.rows.length === 0) {
        return res.status(404).json({ success: false, message: "Sub-category not found." });
      }
      res.json({ success: true, message: "Sub-category and its child items deleted.", data: deleted.rows[0] });
    } catch (err) {
      console.error("Delete sub-category error:", err);
      res.status(500).json({ success: false, message: "Failed to delete sub-category." });
    }
  }
);

export default router;
