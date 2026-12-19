(() => {
    const bookingForm = document.getElementById("booking-form");
    const quantityDialog = document.getElementById("quantity-dialog");
    const seatMap = document.querySelector("[data-seat-map]");

    if (!bookingForm || !seatMap) {
        return;
    }

    const quantityField = document.getElementById("ticket-quantity");
    const quantityOptions = quantityDialog ? [...quantityDialog.querySelectorAll("[data-quantity]")] : [];
    const confirmQuantity = quantityDialog ? quantityDialog.querySelector("[data-confirm-quantity]") : null;
    const quantityError = quantityDialog ? quantityDialog.querySelector("[data-quantity-error]") : null;
    const seatQuantityError = document.getElementById("seat-quantity-error");
    const checkboxes = [...bookingForm.querySelectorAll(".seat-checkbox")];
    const selectedDisplay = document.getElementById("selected-seats");
    const totalDisplay = document.getElementById("total-price");
    const countDisplay = document.getElementById("ticket-count");
    const sectionDisplay = document.getElementById("section-totals");
    const submitButton = document.getElementById("continue-booking");
    const requiredQuantityDisplay = document.querySelector("[data-required-quantity]");
    const inlineQtyButtons = [...document.querySelectorAll("[data-set-qty]")];

    let selectedQuantity = Number(quantityField.value) || 0;
    let isSubmitting = false;

    function setQuantity(newQty) {
        if (newQty < 1 || newQty > 6) return;
        selectedQuantity = newQty;
        quantityField.value = String(newQty);
        if (requiredQuantityDisplay) {
            requiredQuantityDisplay.textContent = String(newQty);
        }

        quantityOptions.forEach((option) => {
            const isMatch = Number(option.dataset.quantity) === newQty;
            option.classList.toggle("is-selected", isMatch);
            option.setAttribute("aria-pressed", String(isMatch));
        });

        inlineQtyButtons.forEach((btn) => {
            const isMatch = Number(btn.dataset.setQty) === newQty;
            btn.classList.toggle("active", isMatch);
            btn.setAttribute("aria-pressed", String(isMatch));
        });

        if (confirmQuantity) {
            confirmQuantity.disabled = false;
        }
        if (quantityError) {
            quantityError.hidden = true;
        }

        // If currently selected seats exceed new quantity, trim excess
        const checkedBoxes = checkboxes.filter((b) => b.checked);
        if (checkedBoxes.length > selectedQuantity) {
            checkedBoxes.slice(selectedQuantity).forEach((b) => {
                b.checked = false;
            });
        }

        updateBooking();
    }

    // Modal quantity selection
    quantityOptions.forEach((option) => {
        option.addEventListener("click", () => {
            setQuantity(Number(option.dataset.quantity));
        });
    });

    if (confirmQuantity && quantityDialog) {
        confirmQuantity.addEventListener("click", () => {
            if (selectedQuantity < 1 || selectedQuantity > 6) {
                if (quantityError) {
                    quantityError.textContent = "Choose between 1 and 6 tickets.";
                    quantityError.hidden = false;
                }
                return;
            }
            quantityDialog.hidden = true;
            seatMap.hidden = false;
            checkboxes.find((b) => !b.disabled)?.focus();
            updateBooking();
        });

        quantityDialog.querySelector("[data-close-quantity]")?.addEventListener("click", () => {
            window.location.assign(bookingForm.dataset.showtimesUrl || "/");
        });

        quantityDialog.addEventListener("keydown", (event) => {
            if (event.key === "Escape") {
                event.preventDefault();
                window.location.assign(bookingForm.dataset.showtimesUrl || "/");
            }
        });
    }

    // Inline quantity switcher
    inlineQtyButtons.forEach((btn) => {
        btn.addEventListener("click", () => {
            setQuantity(Number(btn.dataset.setQty));
        });
    });

    if (selectedQuantity) {
        setQuantity(selectedQuantity);
    } else if (quantityOptions.length > 0) {
        if (confirmQuantity) confirmQuantity.disabled = true;
    }

    /**
     * Allow free seat selection and deselection across all rows and sections
     * within the current showtime, bounded by the chosen ticket quantity.
     */
    checkboxes.forEach((checkbox) => {
        checkbox.addEventListener("change", () => {
            if (checkbox.disabled) {
                checkbox.checked = false;
                return;
            }

            if (selectedQuantity < 1) {
                checkbox.checked = false;
                if (seatQuantityError) {
                    seatQuantityError.textContent = "Choose a ticket quantity from 1 to 6 first.";
                }
                return;
            }

            const selectedNow = checkboxes.filter((b) => b.checked);
            if (checkbox.checked && selectedNow.length > selectedQuantity) {
                checkbox.checked = false;
                if (seatQuantityError) {
                    seatQuantityError.textContent =
                        `You already selected ${selectedQuantity} seat${selectedQuantity === 1 ? "" : "s"}. Deselect a seat or increase Tickets above.`;
                }
                updateBooking(true);
                return;
            }

            updateBooking(false);
        });
    });

    function updateBooking(preserveMessage = false) {
        const selected = checkboxes.filter((box) => box.checked);
        const sectionTotals = new Map();
        let total = 0;

        selected.forEach((checkbox) => {
            const price = Number(checkbox.dataset.price) || 0;
            const section = checkbox.dataset.section || "General";
            total += price;
            const entry = sectionTotals.get(section) || { count: 0, amount: 0 };
            entry.count += 1;
            entry.amount += price;
            sectionTotals.set(section, entry);
        });

        if (selectedDisplay) {
            selectedDisplay.textContent = selected
                .map((b) => {
                    const price = Number(b.dataset.price) || 0;
                    return `${b.value} (₹${price.toFixed(2)})`;
                })
                .join(", ") || "None";
        }
        if (countDisplay) {
            countDisplay.textContent = String(selected.length);
        }
        if (totalDisplay) {
            totalDisplay.textContent = total.toFixed(2);
        }
        if (sectionDisplay) {
            sectionDisplay.textContent = [...sectionTotals.entries()]
                .map(([section, entry]) => `${section} (${entry.count}): ₹${entry.amount.toFixed(2)}`)
                .join(" · ") || "None";
        }

        const exactCount = selected.length === selectedQuantity;
        if (submitButton && !isSubmitting) {
            submitButton.disabled = !exactCount;
        }

        if (seatQuantityError && !preserveMessage) {
            if (exactCount || selected.length === 0) {
                seatQuantityError.textContent = "";
            } else if (selected.length < selectedQuantity) {
                const diff = selectedQuantity - selected.length;
                seatQuantityError.textContent = `Select ${diff} more seat${diff === 1 ? "" : "s"} from any section.`;
            } else {
                seatQuantityError.textContent = `You selected ${selected.length} seats. Choose exactly ${selectedQuantity}.`;
            }
        }
    }

    // Double-click prevention and submission validation
    bookingForm.addEventListener("submit", (event) => {
        const selected = checkboxes.filter((box) => box.checked);
        if (selected.length !== selectedQuantity) {
            event.preventDefault();
            if (seatQuantityError) {
                seatQuantityError.textContent = `Please choose exactly ${selectedQuantity} seat${selectedQuantity === 1 ? "" : "s"} before continuing.`;
            }
            submitButton?.focus();
            return;
        }

        if (isSubmitting) {
            event.preventDefault();
            return;
        }

        isSubmitting = true;
        if (submitButton) {
            submitButton.disabled = true;
            const textSpan = submitButton.querySelector(".btn-text");
            const spinnerSpan = submitButton.querySelector(".btn-spinner");
            if (textSpan) textSpan.textContent = "Reserving tickets...";
            if (spinnerSpan) spinnerSpan.hidden = false;
        }
    });

    updateBooking();
})();
