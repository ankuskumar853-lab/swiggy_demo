const taskInput = document.getElementById("task-input");
const addButton = document.getElementById("add-button");
const taskList = document.getElementById("task-list");

function showTasks() {
  let tasks = JSON.parse(localStorage.getItem("tasks")) || [];

  taskList.innerHTML = "";

  tasks.forEach((task, index) => {
    const li = document.createElement("li");

    li.textContent = task;

    const deleteButton = document.createElement("button");
    deleteButton.textContent = "Delete";
    deleteButton.classList.add("delete-btn");

    deleteButton.addEventListener("click", () => {
      tasks.splice(index, 1);

      localStorage.setItem("tasks", JSON.stringify(tasks));

      showTasks();
    });

    li.appendChild(deleteButton);
 
    taskList.appendChild(li);
  });
}

addButton.addEventListener("click", () => {
  const task = taskInput.value.trim();

  if (task === "") return;

  let tasks = JSON.parse(localStorage.getItem("tasks")) || [];

  tasks.push(task);

  localStorage.setItem("tasks", JSON.stringify(tasks));

  taskInput.value = "";

  showTasks();
});

showTasks();