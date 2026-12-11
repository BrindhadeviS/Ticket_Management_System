import { Router } from "express";
import pool from "../../config/db.js";
import authMiddleware from "../../middleware/auth.middleware.js";
import roleMiddleware from "../../middleware/role.middleware.js";

const router = Router();

// Ensure departments table exists and has initial values (without resurrecting deleted defaults)
let initialized = false;
async function initDepartmentsTable() {
  if (initialized) return;
  try {
    await pool.query(`
      CREATE TABLE IF NOT EXISTS departments (
        department_id SERIAL PRIMARY KEY,
        name VARCHAR(100) UNIQUE NOT NULL,
        active BOOLEAN DEFAULT true,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
      );
    `);

    const countRes = await pool.query(`SELECT COUNT(*)::int AS cnt FROM departments`);
    if ((countRes.rows[0]?.cnt ?? 0) === 0) {
      const defaultDepts = [
        "Engineering",
        "IT Infrastructure",
        "IT Operations",
        "HR",
        "Finance",
      ];
      for (const d of defaultDepts) {
        await pool.query(
          `INSERT INTO departments (name) VALUES ($1) ON CONFLICT (name) DO NOTHING`,
          [d]
        );
      }
    }

    // Sync any departments actively referenced by employees or category_department_mapping
    await pool.query(`
      INSERT INTO departments (name)
      SELECT DISTINCT department FROM (
        SELECT department FROM category_department_mapping WHERE department IS NOT NULL AND TRIM(department) <> ''
        UNION
        SELECT department FROM employees WHERE department IS NOT NULL AND TRIM(department) <> ''
      ) existing
      ON CONFLICT (name) DO NOTHING;
    `);

    initialized = true;
  } catch (err) {
    console.error("Failed to initialize departments table:", err.message);
  }
}

/**
 * GET /api/departments
 * Default: returns active departments sorted by name.
 * With ?include_inactive=true: returns all departments with employee_count & mapped_categories.
 */
router.get("/", async (req, res) => {
  await initDepartmentsTable();
  const includeInactive = req.query.include_inactive === "true";

  try {
    if (includeInactive) {
      const result = await pool.query(`
        SELECT
          d.department_id,
          d.name,
          d.active,
          d.created_at,
          (
            SELECT COUNT(*)::int
            FROM employees e
            WHERE LOWER(TRIM(e.department)) = LOWER(TRIM(d.name))
          ) AS employee_count,
          COALESCE(
            (
              SELECT json_agg(
                json_build_object(
                  'category_id', c.category_id,
                  'name', c.name,
                  'active', c.active
                ) ORDER BY c.sort_order ASC, c.name ASC
              )
              FROM category_department_mapping m
              JOIN categories c ON c.category_id = m.category_id
              WHERE LOWER(TRIM(m.department)) = LOWER(TRIM(d.name))
            ),
            '[]'::json
          ) AS mapped_categories
        FROM departments d
        ORDER BY d.name ASC
      `);
      return res.json({ success: true, data: result.rows });
    }

    const result = await pool.query(
      `SELECT department_id, name, active, created_at
       FROM departments
       WHERE active = true
       ORDER BY name ASC`
    );
    res.json({ success: true, data: result.rows });
  } catch (err) {
    console.error("Fetch departments error:", err);
    res.status(500).json({ success: false, message: "Failed to fetch departments" });
  }
});

/**
 * GET /api/departments/:id/employees
 * Admin lists employees currently assigned to a department (for inline reassignment before delete).
 */
router.get(
  "/:id/employees",
  authMiddleware,
  roleMiddleware("Admin"),
  async (req, res) => {
    await initDepartmentsTable();
    const deptId = Number(req.params.id);
    if (isNaN(deptId)) {
      return res.status(400).json({ success: false, message: "Invalid department ID." });
    }
    try {
      const deptRes = await pool.query(
        `SELECT department_id, name FROM departments WHERE department_id = $1`,
        [deptId]
      );
      if (deptRes.rows.length === 0) {
        return res.status(404).json({ success: false, message: "Department not found." });
      }
      const empRes = await pool.query(
        `SELECT e.employee_id, e.name, e.email, e.role, e.department, e.active, e.manager_id,
                m.name AS manager_name,
                (
                  SELECT COUNT(*)::int
                  FROM employees r
                  WHERE r.manager_id = e.employee_id AND r.active = true
                ) AS direct_report_count
         FROM employees e
         LEFT JOIN employees m ON m.employee_id = e.manager_id
         WHERE LOWER(TRIM(e.department)) = LOWER(TRIM($1))
         ORDER BY
           CASE WHEN e.role = 'Approver' THEN 0 WHEN e.role = 'Admin' THEN 1 ELSE 2 END ASC,
           e.name ASC`,
        [deptRes.rows[0].name]
      );
      res.json({ success: true, data: empRes.rows });
    } catch (err) {
      console.error("Fetch department employees error:", err);
      res.status(500).json({ success: false, message: "Failed to fetch department employees." });
    }
  }
);

/**
 * PUT /api/departments/:id/reassign-employee
 * Admin reassigns an employee from this department to another active department (with manager validation).
 * Body: { employee_id: number, new_department: string, new_manager_id?: number | null }
 */
router.put(
  "/:id/reassign-employee",
  authMiddleware,
  roleMiddleware("Admin"),
  async (req, res) => {
    await initDepartmentsTable();
    const deptId = Number(req.params.id);
    const { employee_id, new_department, new_manager_id } = req.body || {};

    if (isNaN(deptId)) {
      return res.status(400).json({ success: false, message: "Invalid department ID." });
    }
    if (!employee_id || isNaN(Number(employee_id))) {
      return res.status(400).json({ success: false, message: "Valid employee_id is required." });
    }
    if (!new_department || typeof new_department !== "string" || !new_department.trim()) {
      return res.status(400).json({ success: false, message: "Target department is required." });
    }

    const targetDeptName = new_department.trim();
    try {
      const empCheck = await pool.query(
        `SELECT employee_id, name, email, role, department, manager_id FROM employees WHERE employee_id = $1`,
        [Number(employee_id)]
      );
      if (empCheck.rows.length === 0) {
        return res.status(404).json({ success: false, message: "Employee not found." });
      }
      const emp = empCheck.rows[0];

      const targetRes = await pool.query(
        `SELECT department_id, name, active FROM departments WHERE LOWER(TRIM(name)) = LOWER($1)`,
        [targetDeptName]
      );
      if (targetRes.rows.length === 0 || !targetRes.rows[0].active) {
        return res.status(400).json({
          success: false,
          message: `Target department "${targetDeptName}" does not exist or is inactive.`,
        });
      }

      const canonicalTarget = targetRes.rows[0].name;
      const isDeptChanging = emp.department.trim().toLowerCase() !== canonicalTarget.toLowerCase();

      // Guard: if moving a Manager (Approver) to a different department, block if they still have active direct reports
      if (isDeptChanging && emp.role === "Approver") {
        const reportsRes = await pool.query(
          `SELECT COUNT(*)::int AS cnt FROM employees WHERE manager_id = $1 AND active = true`,
          [emp.employee_id]
        );
        const reportCnt = reportsRes.rows[0]?.cnt ?? 0;
        if (reportCnt > 0) {
          return res.status(409).json({
            success: false,
            message: `Cannot move manager "${emp.name}": ${reportCnt} active employee(s) still report to them. Reassign those employees' manager first.`,
          });
        }
      }

      // Guard: if role is Employee, require a valid active manager (Approver) in the target department
      let nextManagerId = null;
      if (emp.role === "Employee") {
        if (!new_manager_id || isNaN(Number(new_manager_id))) {
          return res.status(400).json({
            success: false,
            message: `Please select a manager from "${canonicalTarget}" for this employee.`,
          });
        }
        const mgrRes = await pool.query(
          `SELECT employee_id, name, role, department, active
           FROM employees
           WHERE employee_id = $1`,
          [Number(new_manager_id)]
        );
        if (
          mgrRes.rows.length === 0 ||
          !mgrRes.rows[0].active ||
          mgrRes.rows[0].role !== "Approver" ||
          mgrRes.rows[0].department.trim().toLowerCase() !== canonicalTarget.toLowerCase()
        ) {
          return res.status(400).json({
            success: false,
            message: `Selected manager must be an active Approver in "${canonicalTarget}".`,
          });
        }
        nextManagerId = Number(new_manager_id);
      }

      const upd = await pool.query(
        `UPDATE employees
         SET department = $1, manager_id = $2
         WHERE employee_id = $3
         RETURNING employee_id, name, email, role, department, manager_id`,
        [canonicalTarget, nextManagerId, Number(employee_id)]
      );

      res.json({ success: true, data: upd.rows[0] });
    } catch (err) {
      console.error("Reassign employee error:", err);
      res.status(500).json({ success: false, message: "Failed to reassign employee." });
    }
  }
);

/**
 * POST /api/departments
 * Admin creates a new department.
 * Body: { name: string, category_ids?: number[] }
 */
router.post(
  "/",
  authMiddleware,
  roleMiddleware("Admin"),
  async (req, res) => {
    await initDepartmentsTable();
    const { name, category_ids } = req.body;

    if (!name || typeof name !== "string" || !name.trim()) {
      return res.status(400).json({ success: false, message: "Department name is required." });
    }

    const trimmedName = name.trim();

    if (trimmedName.length < 2) {
      return res.status(400).json({ success: false, message: "Department name must be at least 2 characters long." });
    }

    if (trimmedName.length > 100) {
      return res.status(400).json({ success: false, message: "Department name cannot exceed 100 characters." });
    }

    const client = await pool.connect();
    try {
      await client.query("BEGIN");

      const existing = await client.query(
        `SELECT department_id, name FROM departments WHERE LOWER(TRIM(name)) = LOWER($1)`,
        [trimmedName]
      );

      if (existing.rows.length > 0) {
        await client.query("ROLLBACK");
        return res.status(409).json({
          success: false,
          message: `Department "${trimmedName}" already exists.`,
        });
      }

      const result = await client.query(
        `INSERT INTO departments (name) VALUES ($1) RETURNING department_id, name, active, created_at`,
        [trimmedName]
      );

      if (Array.isArray(category_ids) && category_ids.length > 0) {
        for (const rawCid of category_ids) {
          const cid = Number(rawCid);
          if (!isNaN(cid)) {
            await client.query(
              `INSERT INTO category_department_mapping (category_id, department)
               VALUES ($1, $2)
               ON CONFLICT (category_id, department) DO NOTHING`,
              [cid, trimmedName]
            );
          }
        }
      }

      await client.query("COMMIT");
      res.status(201).json({ success: true, data: result.rows[0] });
    } catch (err) {
      await client.query("ROLLBACK");
      console.error("Create department error:", err);
      res.status(500).json({ success: false, message: "Failed to create department." });
    } finally {
      client.release();
    }
  }
);

/**
 * PUT /api/departments/:id
 * Admin updates department name (cascading to employees & category_department_mapping),
 * active status, and/or mapped category_ids.
 * Body: { name?: string, active?: boolean, category_ids?: number[] }
 */
router.put(
  "/:id",
  authMiddleware,
  roleMiddleware("Admin"),
  async (req, res) => {
    await initDepartmentsTable();
    const deptId = Number(req.params.id);
    if (isNaN(deptId)) {
      return res.status(400).json({ success: false, message: "Invalid department ID." });
    }

    const { name, active, category_ids } = req.body || {};
    const client = await pool.connect();

    try {
      await client.query("BEGIN");

      const currentRes = await client.query(
        `SELECT department_id, name, active FROM departments WHERE department_id = $1 FOR UPDATE`,
        [deptId]
      );
      if (currentRes.rows.length === 0) {
        await client.query("ROLLBACK");
        return res.status(404).json({ success: false, message: "Department not found." });
      }

      const current = currentRes.rows[0];
      let nextName = current.name;
      let nextActive = current.active;

      if (name !== undefined) {
        if (typeof name !== "string" || !name.trim()) {
          await client.query("ROLLBACK");
          return res.status(400).json({ success: false, message: "Department name is required." });
        }
        const trimmed = name.trim();
        if (trimmed.length < 2) {
          await client.query("ROLLBACK");
          return res.status(400).json({ success: false, message: "Department name must be at least 2 characters long." });
        }
        if (trimmed.length > 100) {
          await client.query("ROLLBACK");
          return res.status(400).json({ success: false, message: "Department name cannot exceed 100 characters." });
        }

        const dup = await client.query(
          `SELECT department_id FROM departments WHERE LOWER(TRIM(name)) = LOWER($1) AND department_id <> $2`,
          [trimmed, deptId]
        );
        if (dup.rows.length > 0) {
          await client.query("ROLLBACK");
          return res.status(409).json({ success: false, message: `Department "${trimmed}" already exists.` });
        }
        nextName = trimmed;
      }

      if (active !== undefined) {
        nextActive = Boolean(active);
      }

      // Update departments row
      const updatedRes = await client.query(
        `UPDATE departments SET name = $1, active = $2 WHERE department_id = $3 RETURNING department_id, name, active, created_at`,
        [nextName, nextActive, deptId]
      );

      // Cascade rename to employees and category_department_mapping
      if (nextName !== current.name) {
        await client.query(
          `UPDATE employees SET department = $1 WHERE LOWER(TRIM(department)) = LOWER(TRIM($2))`,
          [nextName, current.name]
        );
        await client.query(
          `UPDATE category_department_mapping SET department = $1 WHERE LOWER(TRIM(department)) = LOWER(TRIM($2))`,
          [nextName, current.name]
        );
      }

      // Sync mapped categories if category_ids provided
      if (Array.isArray(category_ids)) {
        const desiredIds = [...new Set(category_ids.map(Number).filter((n) => !isNaN(n)))];

        const existingMapRes = await client.query(
          `SELECT m.category_id, c.name
           FROM category_department_mapping m
           JOIN categories c ON c.category_id = m.category_id
           WHERE LOWER(TRIM(m.department)) = LOWER(TRIM($1))`,
          [nextName]
        );
        const existingIds = existingMapRes.rows.map((r) => Number(r.category_id));
        const toRemove = existingMapRes.rows.filter((r) => !desiredIds.includes(Number(r.category_id)));
        const toAdd = desiredIds.filter((cid) => !existingIds.includes(cid));

        // Guard: do not allow unmapping a category if this department is its SOLE support department
        for (const rem of toRemove) {
          if (rem.name.trim().toLowerCase() === "others") continue;
          const cntRes = await client.query(
            `SELECT COUNT(*)::int AS cnt FROM category_department_mapping WHERE category_id = $1`,
            [rem.category_id]
          );
          if ((cntRes.rows[0]?.cnt ?? 0) <= 1) {
            await client.query("ROLLBACK");
            return res.status(409).json({
              success: false,
              message: `Cannot unmap "${rem.name}" — "${nextName}" is its only mapped support department. Map another department to "${rem.name}" first.`,
            });
          }
        }

        for (const rem of toRemove) {
          await client.query(
            `DELETE FROM category_department_mapping WHERE category_id = $1 AND LOWER(TRIM(department)) = LOWER(TRIM($2))`,
            [rem.category_id, nextName]
          );
        }

        for (const cid of toAdd) {
          await client.query(
            `INSERT INTO category_department_mapping (category_id, department)
             VALUES ($1, $2)
             ON CONFLICT (category_id, department) DO NOTHING`,
            [cid, nextName]
          );
        }
      }

      await client.query("COMMIT");
      res.json({ success: true, data: updatedRes.rows[0] });
    } catch (err) {
      await client.query("ROLLBACK");
      console.error("Update department error:", err);
      res.status(500).json({ success: false, message: "Failed to update department." });
    } finally {
      client.release();
    }
  }
);

/**
 * DELETE /api/departments/:id
 * Admin deletes a department ONLY if:
 *  1) 0 employees belong to it
 *  2) No non-"Others" category relies on it as its sole mapped support department
 */
router.delete(
  "/:id",
  authMiddleware,
  roleMiddleware("Admin"),
  async (req, res) => {
    await initDepartmentsTable();
    const { id } = req.params;

    const client = await pool.connect();
    try {
      await client.query("BEGIN");

      let deptRes;
      if (!isNaN(Number(id))) {
        deptRes = await client.query(
          `SELECT department_id, name FROM departments WHERE department_id = $1 FOR UPDATE`,
          [Number(id)]
        );
      } else {
        deptRes = await client.query(
          `SELECT department_id, name FROM departments WHERE LOWER(TRIM(name)) = LOWER(TRIM($1)) FOR UPDATE`,
          [id]
        );
      }

      if (deptRes.rows.length === 0) {
        await client.query("ROLLBACK");
        return res.status(404).json({ success: false, message: "Department not found." });
      }

      const dept = deptRes.rows[0];

      // 1) Block if employees exist
      const empRes = await pool.query(
        `SELECT employee_id, name, email, role
         FROM employees
         WHERE LOWER(TRIM(department)) = LOWER(TRIM($1))
         ORDER BY name ASC`,
        [dept.name]
      );
      if (empRes.rows.length > 0) {
        await client.query("ROLLBACK");
        return res.status(409).json({
          success: false,
          message: `Cannot delete "${dept.name}": ${empRes.rows.length} employee(s) are still assigned. Update their department first.`,
          employees: empRes.rows,
        });
      }

      // 2) Block if sole mapped support department for any category (excluding "Others")
      const soleRes = await client.query(
        `SELECT c.category_id, c.name
         FROM category_department_mapping m
         JOIN categories c ON c.category_id = m.category_id
         WHERE LOWER(TRIM(m.department)) = LOWER(TRIM($1))
           AND LOWER(TRIM(c.name)) <> 'others'
           AND (
             SELECT COUNT(*)::int
             FROM category_department_mapping m2
             WHERE m2.category_id = m.category_id
           ) <= 1
         ORDER BY c.name ASC`,
        [dept.name]
      );
      if (soleRes.rows.length > 0) {
        await client.query("ROLLBACK");
        const names = soleRes.rows.map((r) => r.name).join(", ");
        return res.status(409).json({
          success: false,
          message: `Cannot delete "${dept.name}": it is the only mapped support department for ${names}. Map those categories to another department first.`,
          sole_categories: soleRes.rows,
        });
      }

      // Safe to delete: remove any shared category mappings and delete department
      await client.query(
        `DELETE FROM category_department_mapping WHERE LOWER(TRIM(department)) = LOWER(TRIM($1))`,
        [dept.name]
      );
      const deleted = await client.query(
        `DELETE FROM departments WHERE department_id = $1 RETURNING *`,
        [dept.department_id]
      );

      await client.query("COMMIT");
      res.json({ success: true, message: "Department deleted successfully.", data: deleted.rows[0] });
    } catch (err) {
      await client.query("ROLLBACK");
      console.error("Delete department error:", err);
      res.status(500).json({ success: false, message: "Failed to delete department." });
    } finally {
      client.release();
    }
  }
);

export default router;
